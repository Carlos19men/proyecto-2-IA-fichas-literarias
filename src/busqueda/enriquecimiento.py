"""
Funciones de enriquecimiento de nodos del grafo literario.

Dado un nodo encontrado por la búsqueda, estas funciones traen
las relaciones asociadas (obras, críticas, agrupaciones, etc.)
para construir una ficha completa.
"""

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _limpiar_nodo(record_value) -> dict:
    """Convierte un nodo de Neo4j en dict y elimina el campo embedding."""
    nodo = dict(record_value)
    nodo.pop("embedding", None)
    return nodo


def _consultar_relacion(session, cypher: str, ficha_id: str, clave_retorno: str) -> List[dict]:
    """
    Ejecuta una consulta Cypher parametrizada y retorna una lista de dicts.
    Centraliza el manejo de errores para evitar except:pass silenciosos.
    """
    try:
        records = session.run(cypher, fichaId=ficha_id)
        return [_limpiar_nodo(r[clave_retorno]) for r in records]
    except Exception as e:
        logger.warning("Error en consulta de relación (%s): %s", clave_retorno, e)
        return []


def enriquecer_autor(session, autor_nodo: dict) -> Dict[str, Any]:
    """
    Dado un nodo Autor, trae sus obras, críticas, agrupaciones,
    multimedia y mitos/leyendas relacionados.
    """
    ficha_id = autor_nodo.get("fichaId")
    resultado_base = {
        "autor": autor_nodo,
        "obras": [],
        "criticas": [],
        "agrupaciones": [],
        "mitos": [],
        "multimedia": [],
        "antologias": [],
    }

    if not ficha_id:
        return resultado_base

    resultado_base["obras"] = _consultar_relacion(
        session,
        """
        MATCH (a:Autor {fichaId: $fichaId})-[:ESCRIBIO|TIENE_OBRAS]->(o:Obra)
        RETURN DISTINCT o
        """,
        ficha_id, "o",
    )

    # Antologías compiladas por el autor
    resultado_base["antologias"] = _consultar_relacion(
        session,
        """
        MATCH (a:Autor {fichaId: $fichaId})-[:COMPILO]->(an:Antologia)
        RETURN an
        """,
        ficha_id, "an",
    )
    # También antologías-como-Obra vía COMPILO
    obras_compiladas = _consultar_relacion(
        session,
        """
        MATCH (a:Autor {fichaId: $fichaId})-[:COMPILO]->(o:Obra)
        RETURN o
        """,
        ficha_id, "o",
    )
    for o in obras_compiladas:
        if not any(x.get("fichaId") == o.get("fichaId") for x in resultado_base["obras"]):
            resultado_base["obras"].append(o)

    resultado_base["criticas"] = _consultar_relacion(
        session,
        "MATCH (c:Critica)-[:CRITICA_DE]->(a:Autor {fichaId: $fichaId}) RETURN c",
        ficha_id, "c",
    )

    resultado_base["agrupaciones"] = _consultar_relacion(
        session,
        "MATCH (a:Autor {fichaId: $fichaId})-[:PERTENECE_A]->(ag:Agrupacion) RETURN ag",
        ficha_id, "ag",
    )

    resultado_base["mitos"] = _consultar_relacion(
        session,
        "MATCH (a:Autor {fichaId: $fichaId})-[:RELACIONADO_CON]->(ml:MitoLeyenda) RETURN ml",
        ficha_id, "ml",
    )

    resultado_base["multimedia"] = _consultar_relacion(
        session,
        "MATCH (m:Multimedia)-[:ASOCIADA_A]->(a:Autor {fichaId: $fichaId}) RETURN m",
        ficha_id, "m",
    )

    return resultado_base


def enriquecer_obra(session, obra_nodo: dict) -> Dict[str, Any]:
    """
    Dado un nodo Obra, trae el autor asociado (ESCRIBIO o COMPILO) y multimedia.
    """
    ficha_id = obra_nodo.get("fichaId")
    autor = None
    multimedia = []
    via = None

    if ficha_id:
        try:
            records = session.run(
                """
                MATCH (o:Obra {fichaId: $fichaId})
                OPTIONAL MATCH (a1:Autor)-[:ESCRIBIO]->(o)
                OPTIONAL MATCH (a2:Autor)-[:COMPILO]->(o)
                RETURN coalesce(a1, a2) AS a,
                       CASE WHEN a1 IS NOT NULL THEN 'ESCRIBIO'
                            WHEN a2 IS NOT NULL THEN 'COMPILO'
                            ELSE null END AS via
                LIMIT 1
                """,
                fichaId=ficha_id,
            )
            record = records.single()
            if record and record["a"]:
                autor = _limpiar_nodo(record["a"])
                via = record["via"]
        except Exception as e:
            logger.warning("Error al buscar autor de obra %s: %s", ficha_id, e)

        multimedia = _consultar_relacion(
            session,
            "MATCH (m:Multimedia)-[:ASOCIADA_A]->(o:Obra {fichaId: $fichaId}) RETURN m",
            ficha_id, "m",
        )

    return {
        "obra": obra_nodo,
        "autor": autor,
        "multimedia": multimedia,
        "relacion_autor": via,
    }


def enriquecer_antologia(session, antologia_nodo: dict) -> Dict[str, Any]:
    """Compilador, chunks, multimedia y texto propio de una Antología."""
    ficha_id = antologia_nodo.get("fichaId")
    autor = None
    multimedia: List[dict] = []
    chunks: List[dict] = []

    if ficha_id:
        try:
            rec = session.run(
                """
                MATCH (an:Antologia {fichaId: $fichaId})
                OPTIONAL MATCH (a:Autor)-[:COMPILO]->(an)
                RETURN an, a
                LIMIT 1
                """,
                fichaId=ficha_id,
            ).single()
            if rec and rec["a"]:
                autor = _limpiar_nodo(rec["a"])
            elif antologia_nodo.get("autor_antologia") or antologia_nodo.get("autor"):
                nombre = antologia_nodo.get("autor_antologia") or antologia_nodo.get("autor")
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
                    autor = _limpiar_nodo(rec2["a"])
        except Exception as e:
            logger.warning("Error al enriquecer antología %s: %s", ficha_id, e)

        multimedia = _consultar_relacion(
            session,
            "MATCH (m:Multimedia)-[:ASOCIADA_A]->(an:Antologia {fichaId: $fichaId}) RETURN m",
            ficha_id, "m",
        )
        chunks = _consultar_relacion(
            session,
            """
            MATCH (an:Antologia {fichaId: $fichaId})-[:TIENE_CHUNK]->(c:Chunk)
            RETURN c ORDER BY c.order LIMIT 6
            """,
            ficha_id, "c",
        )

    return {
        "antologia": antologia_nodo,
        "antologias": [antologia_nodo],
        "autor": autor,
        "multimedia": multimedia,
        "chunks": [{"chunk": c, "texto": c.get("texto"), "source_file": c.get("source_file")} for c in chunks],
        "entidad_primaria_tipo": "Antologia",
    }


def enriquecer_mito(session, mito_nodo: dict) -> Dict[str, Any]:
    """Mito/leyenda con texto_completo, chunks y multimedia propios (sin autores vecinos)."""
    ficha_id = mito_nodo.get("fichaId")
    multimedia: List[dict] = []
    chunks: List[dict] = []

    if ficha_id:
        multimedia = _consultar_relacion(
            session,
            "MATCH (m:Multimedia)-[:ASOCIADA_A]->(ml:MitoLeyenda {fichaId: $fichaId}) RETURN m",
            ficha_id, "m",
        )
        chunks = _consultar_relacion(
            session,
            """
            MATCH (ml:MitoLeyenda {fichaId: $fichaId})-[:TIENE_CHUNK]->(c:Chunk)
            RETURN c ORDER BY c.order LIMIT 6
            """,
            ficha_id, "c",
        )

    return {
        "mito": mito_nodo,
        "mitos": [mito_nodo],
        "multimedia": multimedia,
        "chunks": [{"chunk": c, "texto": c.get("texto"), "source_file": c.get("source_file")} for c in chunks],
        "entidad_primaria_tipo": "MitoLeyenda",
    }


def merge_enriquecimiento_acotado(
    primario: Dict[str, Any],
    secundarios: List[Dict[str, Any]],
    *,
    ficha_ids_mencionados: Optional[set] = None,
    ficha_ids_conectados: Optional[set] = None,
) -> Dict[str, Any]:
    """
    Fusiona enriquecimientos secundarios solo si están conectados a la primaria
    o fueron mencionados en la consulta.
    """
    out = dict(primario)
    permitidos = set(ficha_ids_mencionados or set()) | set(ficha_ids_conectados or set())

    def _fid(nodo: Optional[dict]) -> Optional[str]:
        if not nodo:
            return None
        return nodo.get("fichaId")

    for parcial in secundarios:
        for key in (
            "chunks",
            "obras",
            "criticas",
            "agrupaciones",
            "mitos",
            "multimedia",
            "revistas",
            "antologias",
        ):
            items = parcial.get(key)
            if not isinstance(items, list):
                continue
            out.setdefault(key, [])
            for item in items:
                # chunks no siempre tienen fichaId de entidad
                if key == "chunks":
                    out[key].append(item)
                    continue
                fid = _fid(item)
                if fid and permitidos and fid not in permitidos:
                    # multimedia: permitir si ya está en el primario
                    if key == "multimedia":
                        mid = item.get("fichaId") or item.get("media_id") or item.get("enlace")
                        if mid and any(
                            (x.get("fichaId") or x.get("media_id") or x.get("enlace")) == mid
                            for x in out.get("multimedia") or []
                        ):
                            continue
                        # solo multimedia de entidades permitidas: se filtra después
                        continue
                    continue
                if fid and any(_fid(x) == fid for x in out[key]):
                    continue
                out[key].append(item)

        # No pisar autor/obra primaria con secundarios ajenos
        if parcial.get("obra") and not out.get("obra"):
            ofid = _fid(parcial["obra"])
            if not permitidos or (ofid in permitidos):
                out["obra"] = parcial["obra"]
        if parcial.get("autor") and not out.get("autor"):
            afid = _fid(parcial["autor"])
            if not permitidos or (afid in permitidos):
                out["autor"] = parcial["autor"]

    return out
