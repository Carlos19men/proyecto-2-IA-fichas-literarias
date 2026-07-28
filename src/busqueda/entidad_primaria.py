"""Resolución de la entidad principal de la respuesta."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from src.busqueda.intencion import (
    ROL_ATRIBUCION,
    ROL_CONTENIDO,
    ROL_IDENTIDAD,
    ROL_MITO,
    ROL_OBRAS_AUTOR,
    ROL_TEMATICO,
    detectar_rol,
)
from src.busqueda.normalizacion import contiene_mencion, etiqueta_nodo, normalizar_texto, solapamiento_tokens

logger = logging.getLogger(__name__)

# Tipos preferidos por rol (orden = prioridad)
_TIPOS_POR_ROL: Dict[str, List[str]] = {
    ROL_IDENTIDAD: ["Autor"],
    ROL_ATRIBUCION: ["Obra", "Antologia", "Autor"],
    ROL_OBRAS_AUTOR: ["Autor", "Obra"],
    ROL_TEMATICO: ["Obra", "Chunk", "Antologia", "MitoLeyenda", "Autor"],
    ROL_MITO: ["MitoLeyenda"],
    ROL_CONTENIDO: ["Chunk", "DocumentoPDF", "Obra"],
    "general": ["Obra", "Autor", "MitoLeyenda", "Antologia", "Chunk"],
}


def _score_candidato(query: str, rol: str, resultado: Dict[str, Any]) -> float:
    nodo = resultado.get("nodo") or {}
    tipo = resultado.get("tipo") or ""
    etiqueta = etiqueta_nodo(tipo, nodo)
    rrf = float(resultado.get("score") or 0)
    overlap = solapamiento_tokens(query, etiqueta) if etiqueta else 0.0
    contiene = 1.0 if (etiqueta and contiene_mencion(query, etiqueta, min_token_overlap=0.5)) else 0.0

    tipos_pref = _TIPOS_POR_ROL.get(rol) or _TIPOS_POR_ROL["general"]
    try:
        tipo_boost = 1.0 + 0.35 * (len(tipos_pref) - tipos_pref.index(tipo)) / max(len(tipos_pref), 1)
    except ValueError:
        tipo_boost = 0.7

    fuente = (resultado.get("fuente") or "").lower()
    fulltext_boost = 1.15 if fuente in {"fulltext", "rrf"} and contiene else 1.0

    # Antología como Obra: boost si el título sugiere antología y el rol es atribución
    if rol == ROL_ATRIBUCION and tipo == "Obra":
        tit = normalizar_texto(etiqueta)
        if "antolog" in tit:
            tipo_boost *= 1.25

    return (0.35 * rrf * 10) + (2.0 * overlap) + (2.5 * contiene) + tipo_boost * fulltext_boost


def _resolver_autor_de_obra(session, obra: dict) -> Optional[dict]:
    fid = obra.get("fichaId")
    if not fid:
        return None
    try:
        # Preferir ESCRIBIO; también COMPILO si existe
        rec = session.run(
            """
            MATCH (o:Obra {fichaId: $fid})
            OPTIONAL MATCH (a1:Autor)-[:ESCRIBIO]->(o)
            OPTIONAL MATCH (a2:Autor)-[:COMPILO]->(o)
            OPTIONAL MATCH (a3:Autor)-[:COMPILO]->(an:Antologia)
            WHERE toLower(coalesce(an.titulo,'')) = toLower(coalesce(o.titulo,''))
               OR an.fichaId = o.fichaId
            RETURN coalesce(a1, a2, a3) AS a
            LIMIT 1
            """,
            fid=fid,
        ).single()
        if rec and rec["a"]:
            a = dict(rec["a"])
            a.pop("embedding", None)
            return a
    except Exception as e:
        logger.warning("No se pudo resolver autor de obra %s: %s", fid, e)
    return None


def _resolver_compilador_antologia(session, antologia: dict) -> Optional[dict]:
    fid = antologia.get("fichaId")
    if not fid:
        return None
    try:
        # Relación COMPILO o propiedad autor_antologia → match Autor
        rec = session.run(
            """
            MATCH (an:Antologia {fichaId: $fid})
            OPTIONAL MATCH (a:Autor)-[:COMPILO]->(an)
            RETURN an, a
            LIMIT 1
            """,
            fid=fid,
        ).single()
        if rec and rec["a"]:
            a = dict(rec["a"])
            a.pop("embedding", None)
            return a
        an = dict(rec["an"]) if rec and rec["an"] else antologia
        nombre = an.get("autor_antologia") or an.get("autor")
        if nombre:
            rec2 = session.run(
                """
                MATCH (a:Autor)
                WHERE toLower(coalesce(a.nombre_completo,'')) CONTAINS toLower($nombre)
                   OR toLower(a.nombres + ' ' + coalesce(a.apellidos,'')) CONTAINS toLower($nombre)
                RETURN a LIMIT 1
                """,
                nombre=nombre,
            ).single()
            if rec2 and rec2["a"]:
                a = dict(rec2["a"])
                a.pop("embedding", None)
                return a
    except Exception as e:
        logger.warning("No se pudo resolver compilador de antología %s: %s", fid, e)
    return None


def resolver_entidad_primaria(
    session,
    query: str,
    resultados: List[Dict[str, Any]],
    *,
    rol: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Elige la entidad principal de la respuesta.

    Returns:
        {
          tipo, fichaId, nodo, score, confidence,
          autor_relacionado?: dict,  # autor/compilador probado
          evidence_ids: [fichaId...]
        }
    """
    if not resultados:
        return None

    rol = rol or detectar_rol(query)
    puntuados: List[tuple[float, Dict[str, Any]]] = []
    for r in resultados:
        if r.get("tipo") == "Multimedia":
            continue
        s = _score_candidato(query, rol, r)
        puntuados.append((s, r))

    if not puntuados:
        return None

    puntuados.sort(key=lambda x: x[0], reverse=True)
    best_score, best = puntuados[0]
    nodo = dict(best.get("nodo") or {})
    tipo = best.get("tipo") or ""
    fid = nodo.get("fichaId") or nodo.get("chunk_id") or nodo.get("doc_id")

    # Si el mejor es Chunk/Documento, preferir entidad literaria enlazada si existe en top
    if tipo in {"Chunk", "DocumentoPDF"}:
        for s, r in puntuados[1:6]:
            if r.get("tipo") in {"Obra", "Autor", "MitoLeyenda", "Antologia"}:
                # Solo si hay overlap razonable con la query o score cercano
                if s >= best_score * 0.55 or contiene_mencion(
                    query, etiqueta_nodo(r["tipo"], r.get("nodo") or {})
                ):
                    best_score, best = s, r
                    nodo = dict(best.get("nodo") or {})
                    tipo = best.get("tipo") or ""
                    fid = nodo.get("fichaId")
                    break

    autor_rel = None
    if tipo == "Obra":
        autor_rel = _resolver_autor_de_obra(session, nodo)
        # Si es antología-como-obra y no hay ESCRIBIO, intentar por título en Antologia
        if not autor_rel and "antolog" in normalizar_texto(etiqueta_nodo("Obra", nodo)):
            try:
                rec = session.run(
                    """
                    MATCH (an:Antologia)
                    WHERE toLower(an.titulo) CONTAINS 'antolog'
                      AND (
                        toLower(an.titulo) = toLower($t)
                        OR toLower(an.titulo) CONTAINS toLower($t)
                        OR toLower($t) CONTAINS toLower(an.titulo)
                      )
                    RETURN an LIMIT 1
                    """,
                    t=nodo.get("titulo") or "",
                ).single()
                if rec and rec["an"]:
                    an = dict(rec["an"])
                    an.pop("embedding", None)
                    autor_rel = _resolver_compilador_antologia(session, an)
            except Exception:
                pass
    elif tipo == "Antologia":
        autor_rel = _resolver_compilador_antologia(session, nodo)

    # Confianza: overlap fuerte o tipo preferido + score
    etiqueta = etiqueta_nodo(tipo, nodo)
    overlap = solapamiento_tokens(query, etiqueta) if etiqueta else 0.0
    confidence = min(1.0, 0.35 + 0.4 * overlap + (0.2 if best_score > 3 else 0.0))
    if rol == ROL_MITO and tipo != "MitoLeyenda":
        # Buscar mito explícito en resultados
        for s, r in puntuados:
            if r.get("tipo") == "MitoLeyenda":
                best_score, best = s, r
                nodo = dict(best.get("nodo") or {})
                tipo = "MitoLeyenda"
                fid = nodo.get("fichaId")
                autor_rel = None
                confidence = max(confidence, 0.7)
                break
        else:
            confidence = min(confidence, 0.35)

    if rol == ROL_OBRAS_AUTOR and tipo != "Autor":
        for s, r in puntuados:
            if r.get("tipo") == "Autor" and contiene_mencion(
                query, etiqueta_nodo("Autor", r.get("nodo") or {})
            ):
                best_score, best = s, r
                nodo = dict(best.get("nodo") or {})
                tipo = "Autor"
                fid = nodo.get("fichaId")
                autor_rel = None
                confidence = max(confidence, 0.75)
                break

    # Temático: no anclar a un Autor solo porque el vector lo rankeó alto
    if rol == ROL_TEMATICO and tipo == "Autor":
        if not contiene_mencion(query, etiqueta):
            for s, r in puntuados:
                if r.get("tipo") in {"Obra", "Antologia", "Chunk", "MitoLeyenda"}:
                    best_score, best = s, r
                    nodo = dict(best.get("nodo") or {})
                    tipo = best.get("tipo") or ""
                    fid = nodo.get("fichaId") or nodo.get("chunk_id") or nodo.get("doc_id")
                    autor_rel = _resolver_autor_de_obra(session, nodo) if tipo == "Obra" else None
                    etiqueta = etiqueta_nodo(tipo, nodo)
                    overlap = solapamiento_tokens(query, etiqueta) if etiqueta else 0.0
                    confidence = min(0.55, 0.25 + 0.3 * overlap)
                    break
            else:
                confidence = min(confidence, 0.3)

    if rol == ROL_IDENTIDAD and tipo != "Autor":
        for s, r in puntuados:
            if r.get("tipo") == "Autor" and contiene_mencion(
                query, etiqueta_nodo("Autor", r.get("nodo") or {})
            ):
                best_score, best = s, r
                nodo = dict(best.get("nodo") or {})
                tipo = "Autor"
                fid = nodo.get("fichaId")
                autor_rel = None
                confidence = max(confidence, 0.8)
                break

    evidence = [fid] if fid else []
    if autor_rel and autor_rel.get("fichaId"):
        evidence.append(autor_rel["fichaId"])

    return {
        "tipo": tipo,
        "fichaId": fid,
        "nodo": nodo,
        "score": best_score,
        "confidence": confidence,
        "autor_relacionado": autor_rel,
        "evidence_ids": evidence,
        "rol": rol,
    }


def entidades_permitidas_para_imagenes(
    primaria: Dict[str, Any],
    datos: Dict[str, Any],
) -> List[tuple[str, dict]]:
    """
    Lista acotada de entidades cuyas imágenes pueden mostrarse.
    Obra → obra + autor probado; Autor → autor (+ obras propias en datos);
    Mito/Antologia/Revista → solo esa entidad.
    """
    out: List[tuple[str, dict]] = []
    vistos: set = set()

    def _add(tipo: str, nodo: Optional[dict]) -> None:
        if not nodo or not isinstance(nodo, dict):
            return
        fid = nodo.get("fichaId")
        key = fid or f"{tipo}:{id(nodo)}"
        if key in vistos:
            return
        vistos.add(key)
        out.append((tipo, nodo))

    tipo = primaria.get("tipo")
    nodo = primaria.get("nodo") or {}
    autor_rel = primaria.get("autor_relacionado")

    if tipo == "Obra":
        _add("Obra", nodo)
        _add("Autor", autor_rel or datos.get("autor"))
    elif tipo == "Antologia":
        _add("Antologia", nodo)
        _add("Autor", autor_rel)
    elif tipo == "Autor":
        _add("Autor", nodo)
        # Solo obras que ya estén en datos y pertenezcan al autor (todas las de datos.obras
        # tras enrich scoped deberían ser suyas)
        for o in (datos.get("obras") or [])[:3]:
            _add("Obra", o)
        if datos.get("obra"):
            _add("Obra", datos["obra"])
    elif tipo == "MitoLeyenda":
        _add("MitoLeyenda", nodo)
    elif tipo == "Revista":
        _add("Revista", nodo)
    else:
        # Chunk/Documento: permitir obra/autor si ya están en datos
        _add("Obra", datos.get("obra"))
        _add("Autor", datos.get("autor"))

    return out
