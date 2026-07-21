"""
Asigna chunks de libros (PDF/DOCX) a Obra / Revista / MitoLeyenda.

Los libros enteros viven en Chunks ligados a la entidad destino; no se vuelcan
en `texto_completo` (ese campo queda para relatos cortos de ficha, p. ej. mitos).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from src.ingestion.merger import (
    _UMBRAL_MATCH_MULTIMEDIA,
    _dice_sim,
    _normalizar_para_match,
)
from src.ingestion.schemas import ChunkSchema, FichaLiterariaSchema, Multimedia


def _nombre_archivo(valor: Optional[str]) -> str:
    if not valor:
        return ""
    return Path(str(valor).replace("\\", "/")).name


def _meta_chunk(chunk: Any) -> dict:
    if isinstance(chunk, dict):
        md = chunk.get("metadata")
        if md is None:
            chunk["metadata"] = {}
            return chunk["metadata"]
        if not isinstance(md, dict):
            chunk["metadata"] = {}
            return chunk["metadata"]
        return md
    if getattr(chunk, "metadata", None) is None:
        chunk.metadata = {}
    return chunk.metadata


def _indexar_media(
    por_doc: dict[str, tuple[str, Optional[str]]],
    por_nombre: dict[str, tuple[str, Optional[str]]],
    media: Multimedia,
    destino: str,
    titulo_destino: Optional[str],
) -> None:
    doc_id = getattr(media, "doc_id", None)
    if doc_id:
        por_doc[str(doc_id)] = (destino, titulo_destino)
    for raw in (getattr(media, "nombre", None), media.enlace):
        nombre = _nombre_archivo(raw)
        if nombre:
            por_nombre[_normalizar_para_match(nombre)] = (destino, titulo_destino)


def _indices_desde_multimedia_items(
    items: list[dict],
) -> tuple[dict[str, tuple[str, Optional[str]]], dict[str, tuple[str, Optional[str]]]]:
    por_doc: dict[str, tuple[str, Optional[str]]] = {}
    por_nombre: dict[str, tuple[str, Optional[str]]] = {}
    for item in items:
        destino = (item.get("destino") or "").strip().lower()
        # Solo destinos de contenido literario (libros/revistas/mitos)
        if destino not in ("obra", "mito", "revista", "antologia"):
            continue
        titulo = item.get("titulo_destino")
        doc_id = item.get("doc_id")
        if doc_id:
            por_doc[str(doc_id)] = (destino, titulo)
        nombre = _nombre_archivo(item.get("nombre") or item.get("enlace"))
        if nombre:
            por_nombre[_normalizar_para_match(nombre)] = (destino, titulo)
    return por_doc, por_nombre


def _indices_desde_ficha(
    ficha: FichaLiterariaSchema,
) -> tuple[dict[str, tuple[str, Optional[str]]], dict[str, tuple[str, Optional[str]]]]:
    por_doc: dict[str, tuple[str, Optional[str]]] = {}
    por_nombre: dict[str, tuple[str, Optional[str]]] = {}
    if ficha.autor is not None:
        for obra in ficha.autor.obras:
            for media in obra.multimedia:
                _indexar_media(por_doc, por_nombre, media, "obra", obra.titulo)
        for media in ficha.autor.multimedia:
            _indexar_media(por_doc, por_nombre, media, "autor", None)
    for revista in ficha.revistas:
        for media in revista.multimedia:
            _indexar_media(por_doc, por_nombre, media, "revista", revista.titulo)
    for mito in ficha.mitos_leyendas:
        for media in mito.multimedia:
            _indexar_media(por_doc, por_nombre, media, "mito", mito.titulo)
    for antologia in ficha.antologias:
        for media in antologia.multimedia:
            _indexar_media(por_doc, por_nombre, media, "antologia", antologia.titulo)
    return por_doc, por_nombre


def _aplicar_destino(chunk: Any, destino: str, titulo_destino: Optional[str]) -> None:
    md = _meta_chunk(chunk)
    md["destino"] = destino
    if titulo_destino:
        md["titulo_destino"] = titulo_destino


def anotar_chunks_con_destino(
    chunks: list,
    *,
    multimedia_items: Optional[list[dict]] = None,
    ficha: Optional[FichaLiterariaSchema] = None,
) -> list:
    """
    Escribe metadata.destino / metadata.titulo_destino en cada chunk.

    Prioridad: índices de la ficha (multimedia ya adjuntada) > items del request
    > inferencia Dice por nombre de archivo vs títulos de entidades.
    """
    por_doc: dict[str, tuple[str, Optional[str]]] = {}
    por_nombre: dict[str, tuple[str, Optional[str]]] = {}

    if multimedia_items:
        d1, n1 = _indices_desde_multimedia_items(multimedia_items)
        por_doc.update(d1)
        por_nombre.update(n1)
    if ficha is not None:
        d2, n2 = _indices_desde_ficha(ficha)
        # La ficha gana: refleja el destino real tras adjuntar_multimedia
        por_doc.update(d2)
        por_nombre.update(n2)

    for chunk in chunks:
        md = _meta_chunk(chunk)
        if md.get("destino") in ("obra", "mito", "revista", "antologia"):
            continue

        doc_id = None
        source = None
        if isinstance(chunk, dict):
            doc_id = chunk.get("doc_id")
            source = chunk.get("source_file")
        else:
            doc_id = getattr(chunk, "doc_id", None)
            source = getattr(chunk, "source_file", None)

        hit = None
        if doc_id and str(doc_id) in por_doc:
            hit = por_doc[str(doc_id)]
        else:
            clave = _normalizar_para_match(_nombre_archivo(source))
            if clave and clave in por_nombre:
                hit = por_nombre[clave]

        if hit:
            destino, titulo = hit
            if destino in ("obra", "mito", "revista", "antologia"):
                _aplicar_destino(chunk, destino, titulo)
                continue

        if ficha is not None:
            inferido = _inferir_destino_por_nombre(ficha, source)
            if inferido:
                _aplicar_destino(chunk, inferido[0], inferido[1])

    return chunks


def _inferir_destino_por_nombre(
    ficha: FichaLiterariaSchema,
    source_file: Optional[str],
) -> Optional[tuple[str, Optional[str]]]:
    nombre_norm = _normalizar_para_match(_nombre_archivo(source_file))
    if not nombre_norm:
        return None

    candidatos: list[tuple[str, str, Optional[str]]] = []
    if ficha.autor is not None:
        for obra in ficha.autor.obras:
            candidatos.append(("obra", _normalizar_para_match(obra.titulo), obra.titulo))
    for revista in ficha.revistas:
        candidatos.append(("revista", _normalizar_para_match(revista.titulo), revista.titulo))
    for mito in ficha.mitos_leyendas:
        candidatos.append(("mito", _normalizar_para_match(mito.titulo), mito.titulo))
    for antologia in ficha.antologias:
        candidatos.append(("antologia", _normalizar_para_match(antologia.titulo), antologia.titulo))

    mejor = None
    mejor_score = 0.0
    for destino, titulo_norm, titulo in candidatos:
        score = _dice_sim(nombre_norm, titulo_norm)
        if score > mejor_score:
            mejor_score = score
            mejor = (destino, titulo)

    if mejor is not None and mejor_score >= _UMBRAL_MATCH_MULTIMEDIA:
        return mejor

    # Ficha de una sola entidad sin autor: todos los chunks de libro van ahí
    if ficha.autor is None:
        if len(ficha.mitos_leyendas) == 1 and not ficha.revistas and not ficha.antologias:
            return ("mito", ficha.mitos_leyendas[0].titulo)
        if len(ficha.revistas) == 1 and not ficha.mitos_leyendas and not ficha.antologias:
            return ("revista", ficha.revistas[0].titulo)

    return None


def resolver_padre_chunk(
    ficha: FichaLiterariaSchema,
    chunk: ChunkSchema,
    *,
    generar_id_fn,
) -> Optional[tuple[str, str]]:
    """
    Devuelve (label, fichaId) para colgar el chunk, o None → fallback Autor/raíz.
    """
    md = chunk.metadata or {}
    destino = (md.get("destino") or "").strip().lower()
    titulo_destino = md.get("titulo_destino")
    doc_id = getattr(chunk, "doc_id", None)
    source = getattr(chunk, "source_file", None)

    def _obra_id(titulo: str) -> str:
        return generar_id_fn("OBRA", titulo)

    def _revista_id(titulo: str) -> str:
        return generar_id_fn("REVISTA", titulo)

    def _mito_id(titulo: str) -> str:
        return generar_id_fn("MITO", titulo)

    def _antologia_id(titulo: str) -> str:
        return generar_id_fn("ANTOLOGIA", titulo)

    def _match_obra() -> Optional[tuple[str, str]]:
        if ficha.autor is None or not ficha.autor.obras:
            return None
        if titulo_destino:
            tn = _normalizar_para_match(str(titulo_destino))
            for obra in ficha.autor.obras:
                if _normalizar_para_match(obra.titulo) == tn:
                    return ("Obra", _obra_id(obra.titulo))
            for obra in ficha.autor.obras:
                if _dice_sim(tn, _normalizar_para_match(obra.titulo)) >= _UMBRAL_MATCH_MULTIMEDIA:
                    return ("Obra", _obra_id(obra.titulo))
        if doc_id:
            for obra in ficha.autor.obras:
                for media in obra.multimedia:
                    if getattr(media, "doc_id", None) == doc_id:
                        return ("Obra", _obra_id(obra.titulo))
        if source:
            sn = _normalizar_para_match(_nombre_archivo(source))
            for obra in ficha.autor.obras:
                for media in obra.multimedia:
                    nombres = {
                        _normalizar_para_match(_nombre_archivo(getattr(media, "nombre", None))),
                        _normalizar_para_match(_nombre_archivo(media.enlace)),
                    }
                    if sn and sn in nombres:
                        return ("Obra", _obra_id(obra.titulo))
        if destino == "obra" and len(ficha.autor.obras) == 1:
            return ("Obra", _obra_id(ficha.autor.obras[0].titulo))
        return None

    def _match_lista(destino_key: str, label: str, entidades, id_fn) -> Optional[tuple[str, str]]:
        if not entidades:
            return None
        if titulo_destino:
            tn = _normalizar_para_match(str(titulo_destino))
            for ent in entidades:
                if _normalizar_para_match(ent.titulo) == tn:
                    return (label, id_fn(ent.titulo))
        if doc_id:
            for ent in entidades:
                for media in ent.multimedia:
                    if getattr(media, "doc_id", None) == doc_id:
                        return (label, id_fn(ent.titulo))
        if source:
            sn = _normalizar_para_match(_nombre_archivo(source))
            for ent in entidades:
                for media in ent.multimedia:
                    nombres = {
                        _normalizar_para_match(_nombre_archivo(getattr(media, "nombre", None))),
                        _normalizar_para_match(_nombre_archivo(media.enlace)),
                    }
                    if sn and sn in nombres:
                        return (label, id_fn(ent.titulo))
        if destino == destino_key and len(entidades) == 1:
            return (label, id_fn(entidades[0].titulo))
        return None

    if destino == "obra":
        hit = _match_obra()
        if hit:
            return hit
    if destino == "revista":
        hit = _match_lista("revista", "Revista", ficha.revistas, _revista_id)
        if hit:
            return hit
    if destino == "mito":
        hit = _match_lista("mito", "MitoLeyenda", ficha.mitos_leyendas, _mito_id)
        if hit:
            return hit
    if destino == "antologia":
        hit = _match_lista("antologia", "Antologia", ficha.antologias, _antologia_id)
        if hit:
            return hit

    # Sin metadata explícita: intentar por doc_id / archivo en multimedia de entidades
    for probe in ("obra", "revista", "mito", "antologia"):
        if probe == "obra":
            hit = _match_obra()
        elif probe == "revista":
            hit = _match_lista("revista", "Revista", ficha.revistas, _revista_id)
        elif probe == "mito":
            hit = _match_lista("mito", "MitoLeyenda", ficha.mitos_leyendas, _mito_id)
        else:
            hit = _match_lista("antologia", "Antologia", ficha.antologias, _antologia_id)
        if hit:
            return hit

    return None
