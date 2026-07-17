"""Proyección Neo4j para DocumentoPDF, Multimedia y Chunks."""

from __future__ import annotations

import json
import logging
from typing import Iterable, List, Optional

from neo4j import Session

from src.database.connection import db
from src.ingestion.pdf.models import PdfChunkModel, PdfDocumentModel
from src.ingestion.pdf.utils import iter_batches

logger = logging.getLogger(__name__)


def _limpiar(props: dict) -> dict:
    return {k: v for k, v in props.items() if v is not None}


def upsert_documento_pdf(
    session: Session,
    doc: PdfDocumentModel,
    *,
    n_chunks: int = 0,
) -> str:
    props = _limpiar({
        "doc_id": doc.doc_id,
        "nombre": doc.nombre_original,
        "mime": doc.mime,
        "size_bytes": doc.size_bytes,
        "content_sha256": doc.content_sha256,
        "total_paginas": doc.total_paginas,
        "pages_text_layer": doc.pages_text_layer,
        "pages_ocr": doc.pages_ocr,
        "pages_empty": doc.pages_empty,
        "pages_error": doc.pages_error,
        "texto_len": doc.texto_len,
        "texto_sha256": doc.texto_sha256,
        "gridfs_pdf_id": doc.gridfs_pdf_id,
        "gridfs_text_id": doc.gridfs_text_id,
        "estado": doc.estado.value if hasattr(doc.estado, "value") else doc.estado,
        "extractor_version": doc.extractor_version,
        "n_chunks": n_chunks,
        "entity_label": doc.entity_label,
        "entity_ficha_id": doc.entity_ficha_id,
    })
    session.run(
        """
        MERGE (d:DocumentoPDF {doc_id: $doc_id})
        ON CREATE SET d += $props
        ON MATCH  SET d += $props
        """,
        doc_id=doc.doc_id,
        props=props,
    )

    if doc.entity_label and doc.entity_ficha_id:
        label = doc.entity_label
        if label in {"Autor", "Obra", "Revista", "Antologia", "MitoLeyenda"}:
            session.run(
                f"""
                MATCH (d:DocumentoPDF {{doc_id: $doc_id}})
                MATCH (e:{label} {{fichaId: $fichaId}})
                MERGE (d)-[:REFERENCIA_A]->(e)
                """,
                doc_id=doc.doc_id,
                fichaId=doc.entity_ficha_id,
            )
    return doc.doc_id


def upsert_multimedia_pdf(
    session: Session,
    doc: PdfDocumentModel,
    *,
    entity_label: Optional[str] = None,
    entity_ficha_id: Optional[str] = None,
) -> str:
    media_id = f"MEDIA_{doc.doc_id}"
    enlace = f"/api/documentos/{doc.doc_id}/archivo"
    props = _limpiar({
        "fichaId": media_id,
        "enlace": enlace,
        "tipo": "pdf",
        "doc_id": doc.doc_id,
        "nombre": doc.nombre_original,
        "restriccion": "privado",
    })
    session.run(
        """
        MERGE (m:Multimedia {fichaId: $fichaId})
        ON CREATE SET m += $props
        ON MATCH  SET m += $props
        WITH m
        MATCH (d:DocumentoPDF {doc_id: $doc_id})
        MERGE (m)-[:REPRESENTA]->(d)
        """,
        fichaId=media_id,
        props=props,
        doc_id=doc.doc_id,
    )

    label = entity_label or doc.entity_label
    ficha_id = entity_ficha_id or doc.entity_ficha_id
    if label and ficha_id and label in {"Autor", "Obra", "Revista", "Antologia", "MitoLeyenda"}:
        session.run(
            f"""
            MATCH (m:Multimedia {{fichaId: $fichaId}})
            MATCH (e:{label} {{fichaId: $entityId}})
            MERGE (m)-[:ASOCIADA_A]->(e)
            """,
            fichaId=media_id,
            entityId=ficha_id,
        )
    return media_id


def upsert_chunks_for_document(
    session: Session,
    doc: PdfDocumentModel,
    chunks: Iterable[PdfChunkModel],
    *,
    batch_size: int = 50,
) -> int:
    total = 0
    chunk_list = list(chunks)
    for batch in iter_batches(chunk_list, batch_size):
        for ch in batch:
            method = ch.method.value if hasattr(ch.method, "value") else ch.method
            props = _limpiar({
                "chunk_id": ch.chunk_id,
                "doc_id": doc.doc_id,
                "source_file": doc.nombre_original,
                "order": ch.order,
                "texto": ch.texto,
                "page_start": ch.page_start,
                "page_end": ch.page_end,
                "method": method,
                "ocr_confidence": ch.ocr_confidence,
                "texto_sha256": ch.texto_sha256,
                "metadata": json.dumps(ch.metadata, ensure_ascii=False) if ch.metadata else None,
                "embedding": ch.embedding,
            })
            session.run(
                """
                MATCH (d:DocumentoPDF {doc_id: $doc_id})
                MERGE (c:Chunk {chunk_id: $chunk_id})
                ON CREATE SET c += $props
                ON MATCH  SET c += $props
                WITH d, c
                MERGE (d)-[:TIENE_CHUNK]->(c)
                """,
                doc_id=doc.doc_id,
                chunk_id=ch.chunk_id,
                props=props,
            )
            total += 1
    return total


_ENTITY_LABELS = frozenset({"Autor", "Obra", "Revista", "Antologia", "MitoLeyenda"})


def link_document_to_entity(
    session: Session,
    doc_id: str,
    entity_label: str,
    entity_ficha_id: str,
) -> bool:
    """
    Cierra el flujo de ingesta: vincula un DocumentoPDF ya indexado
    a la entidad literaria creada al guardar la ficha.

    Crea/asegura:
      (DocumentoPDF)-[:REFERENCIA_A]->(Entidad)
      (Multimedia)-[:REPRESENTA]->(DocumentoPDF)
      (Multimedia)-[:ASOCIADA_A]->(Entidad)
    """
    if not doc_id or not entity_ficha_id or entity_label not in _ENTITY_LABELS:
        return False

    exists = session.run(
        "MATCH (d:DocumentoPDF {doc_id: $doc_id}) RETURN d.doc_id AS id",
        doc_id=doc_id,
    ).single()
    if not exists:
        logger.warning(
            "DocumentoPDF %s no existe en Neo4j; se omite REFERENCIA_A hacia %s/%s",
            doc_id,
            entity_label,
            entity_ficha_id,
        )
        return False

    session.run(
        f"""
        MATCH (d:DocumentoPDF {{doc_id: $doc_id}})
        MATCH (e:{entity_label} {{fichaId: $fichaId}})
        SET d.entity_label = $label, d.entity_ficha_id = $fichaId
        MERGE (d)-[:REFERENCIA_A]->(e)
        """,
        doc_id=doc_id,
        fichaId=entity_ficha_id,
        label=entity_label,
    )

    media_id = f"MEDIA_{doc_id}"
    enlace = f"/api/documentos/{doc_id}/archivo"
    session.run(
        f"""
        MERGE (m:Multimedia {{enlace: $enlace}})
        ON CREATE SET
            m.fichaId = $mediaId,
            m.tipo = 'pdf',
            m.doc_id = $doc_id,
            m.restriccion = 'privado'
        ON MATCH SET
            m.doc_id = $doc_id,
            m.tipo = coalesce(m.tipo, 'pdf')
        WITH m
        MATCH (d:DocumentoPDF {{doc_id: $doc_id}})
        MERGE (m)-[:REPRESENTA]->(d)
        WITH m
        MATCH (e:{entity_label} {{fichaId: $fichaId}})
        MERGE (m)-[:ASOCIADA_A]->(e)
        """,
        enlace=enlace,
        mediaId=media_id,
        doc_id=doc_id,
        fichaId=entity_ficha_id,
    )
    return True


def persist_document_entity_link(
    doc_id: str,
    entity_label: str,
    entity_ficha_id: str,
) -> None:
    """Persiste entity_* en Mongo para que un re-index conserve el vínculo."""
    if not doc_id or not entity_ficha_id or entity_label not in _ENTITY_LABELS:
        return
    try:
        from src.ingestion.pdf.repository import PdfRepository

        PdfRepository().update_document(
            doc_id,
            entity_label=entity_label,
            entity_ficha_id=entity_ficha_id,
        )
    except Exception as exc:  # noqa: BLE001 — best-effort; Neo4j ya quedó vinculado
        logger.warning(
            "No se pudo actualizar entity_* en Mongo para %s: %s",
            doc_id,
            exc,
        )


def index_document_in_neo4j(
    doc: PdfDocumentModel,
    chunks: List[PdfChunkModel],
    *,
    entity_label: Optional[str] = None,
    entity_ficha_id: Optional[str] = None,
) -> dict:
    """Upsert completo DocumentoPDF + Multimedia + Chunks."""
    if not db.driver:
        raise RuntimeError("Neo4j no está disponible")
    with db.driver.session() as session:
        upsert_documento_pdf(session, doc, n_chunks=len(chunks))
        media_id = upsert_multimedia_pdf(
            session,
            doc,
            entity_label=entity_label,
            entity_ficha_id=entity_ficha_id,
        )
        n = upsert_chunks_for_document(session, doc, chunks)
        # Verificación mínima
        count = session.run(
            """
            MATCH (d:DocumentoPDF {doc_id: $doc_id})-[:TIENE_CHUNK]->(c:Chunk)
            RETURN count(c) AS n
            """,
            doc_id=doc.doc_id,
        ).single()
        indexed = int(count["n"]) if count else 0
        if indexed != len(chunks):
            logger.warning(
                "Conteo chunks Neo4j (%s) != esperado (%s) para %s",
                indexed,
                len(chunks),
                doc.doc_id,
            )
        return {"media_id": media_id, "n_chunks": indexed}
