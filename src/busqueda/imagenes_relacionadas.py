"""
Recolección y filtrado de imágenes relacionadas para el chat.

Toma las entidades ya enriquecidas por GraphRAG y arma una lista
servible de imágenes (máx. CHAT_MAX_RELATED_IMAGES) para mostrar
debajo de la respuesta del asistente.

Las imágenes se acotan a la entidad principal y una lista explícita
de entidades permitidas (no a todo el bag de enriquecimiento).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from src.config import Config
from src.ingestion.media.utils import es_enlace_media_interno, es_url_imagen_directa

logger = logging.getLogger(__name__)

# Cuotas por tipo antes del límite global
_CUOTA_POR_TIPO = {
    "Autor": 2,
    "Obra": 3,
    "Antologia": 2,
    "MitoLeyenda": 3,
    "Revista": 2,
}


def _es_publico(restriccion: Optional[str]) -> bool:
    if not restriccion:
        return True
    valor = str(restriccion).strip().lower()
    return valor in {"publico", "público", "public"}


def _es_imagen_servible(nodo: dict) -> bool:
    tipo = (nodo.get("tipo") or "").strip().lower()
    if tipo and tipo != "imagen":
        return False
    if not _es_publico(nodo.get("restriccion")):
        return False
    enlace = (nodo.get("enlace") or "").strip()
    media_id = nodo.get("media_id")
    if media_id or es_enlace_media_interno(enlace):
        return True
    if es_url_imagen_directa(enlace):
        return True
    return False


def _etiqueta_entidad(tipo: str, nodo: dict) -> str:
    if tipo == "Autor":
        nombre = nodo.get("nombre_completo") or ""
        if not nombre:
            nombre = f"{nodo.get('nombres', '')} {nodo.get('apellidos', '')}".strip()
        return nombre or "Autor"
    return (
        nodo.get("titulo")
        or nodo.get("nombre")
        or nodo.get("nombre_completo")
        or tipo
    )


def _entidades_desde_datos(datos: Dict[str, Any]) -> List[Tuple[str, dict]]:
    """Fallback legacy: ordena entidades del bag (evitar si hay lista explícita)."""
    entidades: List[Tuple[str, dict]] = []
    vistos: set = set()

    def _add(tipo: str, nodo: Optional[dict]) -> None:
        if not nodo or not isinstance(nodo, dict):
            return
        fid = nodo.get("fichaId")
        key = fid or f"{tipo}:{id(nodo)}"
        if key in vistos:
            return
        vistos.add(key)
        entidades.append((tipo, nodo))

    _add("Obra", datos.get("obra"))
    for obra in datos.get("obras") or []:
        _add("Obra", obra)
    _add("Autor", datos.get("autor"))
    _add("Antologia", datos.get("antologia"))
    for revista in datos.get("revistas") or []:
        _add("Revista", revista)
    for antologia in datos.get("antologias") or []:
        _add("Antologia", antologia)
    _add("MitoLeyenda", datos.get("mito"))
    for mito in datos.get("mitos") or []:
        _add("MitoLeyenda", mito)

    return entidades


def _consultar_imagenes_entidad(session, tipo: str, ficha_id: str) -> List[dict]:
    """Solo imágenes con ASOCIADA_A verificada hacia esa entidad."""
    try:
        records = session.run(
            f"""
            MATCH (m:Multimedia)-[:ASOCIADA_A]->(e:{tipo} {{fichaId: $fichaId}})
            WHERE toLower(coalesce(m.tipo, 'imagen')) = 'imagen'
            RETURN m
            """,
            fichaId=ficha_id,
        )
        out = []
        for r in records:
            nodo = dict(r["m"])
            nodo.pop("embedding", None)
            out.append(nodo)
        return out
    except Exception as e:
        logger.warning("Error al consultar imágenes de %s %s: %s", tipo, ficha_id, e)
        return []


def _item_desde_nodo(
    media: dict,
    *,
    entidad_tipo: str,
    entidad_id: Optional[str],
    entidad_nombre: str,
    rank_entidad: int,
) -> Optional[dict]:
    if not _es_imagen_servible(media):
        return None
    enlace = (media.get("enlace") or "").strip()
    media_id = media.get("media_id")
    if media_id and not es_enlace_media_interno(enlace):
        enlace = f"/api/multimedia/{media_id}/archivo"
    if not enlace:
        return None

    item_id = media.get("fichaId") or media_id or enlace
    es_interna = bool(media_id) or es_enlace_media_interno(enlace)
    return {
        "id": str(item_id),
        "url": enlace,
        "nombre": media.get("nombre"),
        "entidad_tipo": entidad_tipo,
        "entidad_id": entidad_id,
        "entidad_nombre": entidad_nombre,
        "width": media.get("width"),
        "height": media.get("height"),
        "_rank_entidad": rank_entidad,
        "_interna": 0 if es_interna else 1,
    }


def recolectar_imagenes_relacionadas(
    session,
    datos: Dict[str, Any],
    *,
    limite: Optional[int] = None,
    entidades_permitidas: Optional[List[Tuple[str, dict]]] = None,
) -> List[Dict[str, Any]]:
    """
    Recolecta imágenes públicas servibles asociadas a entidades permitidas.
    Deduplica por url, aplica cuotas por tipo y limita el resultado.
    """
    max_n = limite if limite is not None else Config.CHAT_MAX_RELATED_IMAGES
    entidades = entidades_permitidas if entidades_permitidas is not None else _entidades_desde_datos(datos)
    candidatos: List[dict] = []
    permitidos_fid = {
        (nodo.get("fichaId"), tipo)
        for tipo, nodo in entidades
        if nodo.get("fichaId")
    }

    # Multimedia del enriquecimiento: solo si pertenece a una entidad permitida
    # (verificado vía Neo4j ASOCIADA_A), no atribuir a la primera entidad.
    for media in datos.get("multimedia") or []:
        mid = media.get("fichaId") or media.get("media_id")
        if not mid:
            # sin id: solo incluir si hay exactamente una entidad permitida
            if len(entidades) != 1:
                continue
            tipo, nodo = entidades[0]
            item = _item_desde_nodo(
                media,
                entidad_tipo=tipo,
                entidad_id=nodo.get("fichaId"),
                entidad_nombre=_etiqueta_entidad(tipo, nodo),
                rank_entidad=0,
            )
            if item:
                candidatos.append(item)
            continue
        try:
            rec = session.run(
                """
                MATCH (m:Multimedia)-[:ASOCIADA_A]->(e)
                WHERE m.fichaId = $mid OR m.media_id = $mid
                RETURN e.fichaId AS fid, labels(e) AS labels
                """,
                mid=str(mid),
            )
            matched = False
            for row in rec:
                fid = row["fid"]
                labels = list(row["labels"] or [])
                for tipo, nodo in entidades:
                    if nodo.get("fichaId") == fid and tipo in labels:
                        item = _item_desde_nodo(
                            media,
                            entidad_tipo=tipo,
                            entidad_id=fid,
                            entidad_nombre=_etiqueta_entidad(tipo, nodo),
                            rank_entidad=0,
                        )
                        if item:
                            candidatos.append(item)
                            matched = True
                        break
                if matched:
                    break
        except Exception as e:
            logger.warning("No se pudo verificar ASOCIADA_A de multimedia %s: %s", mid, e)

    for rank, (tipo, nodo) in enumerate(entidades):
        fid = nodo.get("fichaId")
        if not fid:
            continue
        for media in _consultar_imagenes_entidad(session, tipo, fid):
            item = _item_desde_nodo(
                media,
                entidad_tipo=tipo,
                entidad_id=fid,
                entidad_nombre=_etiqueta_entidad(tipo, nodo),
                rank_entidad=rank,
            )
            if item:
                candidatos.append(item)

        if tipo == "Autor" and nodo.get("imagen_autor"):
            synthetic = {
                "fichaId": f"autor_img:{fid}",
                "enlace": nodo["imagen_autor"],
                "tipo": "imagen",
                "nombre": f"Retrato de {_etiqueta_entidad(tipo, nodo)}",
                "restriccion": "publico",
            }
            item = _item_desde_nodo(
                synthetic,
                entidad_tipo=tipo,
                entidad_id=fid,
                entidad_nombre=_etiqueta_entidad(tipo, nodo),
                rank_entidad=rank,
            )
            if item:
                candidatos.append(item)

    # Deduplicar + cuotas por tipo
    vistos: set = set()
    por_tipo: Dict[str, int] = {}
    unicos: List[dict] = []
    for item in sorted(
        candidatos,
        key=lambda x: (x.get("_rank_entidad", 99), x.get("_interna", 1), x.get("id") or ""),
    ):
        key = (item.get("url") or "").strip().lower()
        if not key or key in vistos:
            continue
        tipo = item.get("entidad_tipo") or "?"
        cuota = _CUOTA_POR_TIPO.get(tipo, 2)
        if por_tipo.get(tipo, 0) >= cuota:
            continue
        # Seguridad: entidad_id debe estar en permitidos si hay lista
        if permitidos_fid:
            eid = item.get("entidad_id")
            if eid and (eid, tipo) not in permitidos_fid:
                # permitir solo coincidencia de id
                if not any(eid == fid for fid, _t in permitidos_fid):
                    continue
        vistos.add(key)
        por_tipo[tipo] = por_tipo.get(tipo, 0) + 1
        clean = {k: v for k, v in item.items() if not k.startswith("_")}
        unicos.append(clean)
        if len(unicos) >= max_n:
            break

    return unicos
