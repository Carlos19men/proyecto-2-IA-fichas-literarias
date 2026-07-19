"""
Repositorio MongoDB/GridFS para documentos PDF, páginas, jobs y chunks.
"""

from __future__ import annotations

import io
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import BinaryIO, Iterable, Optional

from bson import ObjectId
from pymongo import ASCENDING

from src.config import Config
from src.database import mongo
from src.ingestion.pdf.models import (
    DocumentState,
    JobState,
    PageMethod,
    PageState,
    PdfChunkModel,
    PdfDocumentModel,
    PdfJobModel,
    PdfPageModel,
)
from src.ingestion.pdf.utils import (
    EXTRACTOR_VERSION,
    doc_id_from_sha,
    ensure_temp_dir,
    page_separator,
    safe_filename,
    sha256_stream,
    sha256_text,
    utcnow,
)


def _without_mongo_id(raw: Optional[dict]) -> Optional[dict]:
    if raw is None:
        return None
    data = dict(raw)
    data.pop("_id", None)
    return data


class PdfRepository:
    def __init__(self) -> None:
        mongo.ensure_indexes()

    # ─── Upload / documentos ──────────────────────────────────────

    def create_or_get_document(
        self,
        *,
        filename: str,
        stream: BinaryIO,
        mime: str = "application/pdf",
        entity_label: Optional[str] = None,
        entity_ficha_id: Optional[str] = None,
    ) -> tuple[PdfDocumentModel, bool, str]:
        """
        Guarda el PDF en GridFS y crea/reutiliza el documento canónico.
        Retorna (documento, deduplicated, job_id).
        """
        content_sha, size_bytes = sha256_stream(stream)
        doc_id = doc_id_from_sha(content_sha)
        nombre = safe_filename(filename)
        now = utcnow()

        existing = mongo.documents_col().find_one({"content_sha256": content_sha})
        if existing:
            # Mismo contenido: reutilizar documento canónico.
            # - completed: no reencolar; devolver último job
            # - failed: nuevo job de reintento
            # - en progreso: reutilizar job activo
            estado = existing.get("estado")
            if estado == DocumentState.COMPLETED.value:
                latest = mongo.jobs_col().find_one(
                    {"doc_id": doc_id},
                    sort=[("created_at", -1)],
                )
                job_id = latest["job_id"] if latest else self.enqueue_job(doc_id).job_id
                return PdfDocumentModel(**_without_mongo_id(existing)), True, job_id
            if estado == DocumentState.FAILED.value:
                job = self.enqueue_job(doc_id, force_reprocess=True)
                return PdfDocumentModel(**_without_mongo_id(existing)), True, job.job_id
            job = self.enqueue_job(doc_id, force_reprocess=False)
            return PdfDocumentModel(**_without_mongo_id(existing)), True, job.job_id

        grid_id = mongo.pdf_bucket().upload_from_stream(
            nombre,
            stream,
            metadata={
                "doc_id": doc_id,
                "content_sha256": content_sha,
                "mime": mime,
                "uploaded_at": now.isoformat(),
            },
        )

        doc = {
            "doc_id": doc_id,
            "content_sha256": content_sha,
            "nombre_original": nombre,
            "mime": mime,
            "size_bytes": size_bytes,
            "gridfs_pdf_id": str(grid_id),
            "total_paginas": None,
            "pages_text_layer": 0,
            "pages_ocr": 0,
            "pages_empty": 0,
            "pages_error": 0,
            "gridfs_text_id": None,
            "texto_len": 0,
            "texto_sha256": None,
            "estado": DocumentState.QUEUED.value,
            "extractor_version": EXTRACTOR_VERSION,
            "entity_label": entity_label,
            "entity_ficha_id": entity_ficha_id,
            "last_error": None,
            "created_at": now,
            "updated_at": now,
        }
        mongo.documents_col().insert_one(doc)
        job = self.enqueue_job(doc_id)
        return PdfDocumentModel(**_without_mongo_id(doc)), False, job.job_id

    def get_document(self, doc_id: str) -> Optional[PdfDocumentModel]:
        raw = mongo.documents_col().find_one({"doc_id": doc_id})
        return PdfDocumentModel(**_without_mongo_id(raw)) if raw else None

    def update_document(self, doc_id: str, **fields) -> Optional[PdfDocumentModel]:
        fields["updated_at"] = utcnow()
        if "estado" in fields and isinstance(fields["estado"], DocumentState):
            fields["estado"] = fields["estado"].value
        raw = mongo.find_one_and_update(
            mongo.documents_col(),
            {"doc_id": doc_id},
            {"$set": fields},
        )
        return PdfDocumentModel(**_without_mongo_id(raw)) if raw else None

    def download_pdf_to_temp(self, doc_id: str) -> Path:
        doc = self.get_document(doc_id)
        if not doc or not doc.gridfs_pdf_id:
            raise FileNotFoundError(f"Documento PDF no encontrado: {doc_id}")
        temp_dir = ensure_temp_dir(Config.PDF_TEMP_DIR)
        path = temp_dir / f"{doc_id}.pdf"
        with open(path, "wb") as out:
            mongo.pdf_bucket().download_to_stream(ObjectId(doc.gridfs_pdf_id), out)
        return path

    def open_pdf_stream(self, doc_id: str) -> BinaryIO:
        doc = self.get_document(doc_id)
        if not doc or not doc.gridfs_pdf_id:
            raise FileNotFoundError(f"Documento PDF no encontrado: {doc_id}")
        return mongo.pdf_bucket().open_download_stream(ObjectId(doc.gridfs_pdf_id))

    # ─── Páginas ──────────────────────────────────────────────────

    def upsert_page(self, page: PdfPageModel) -> PdfPageModel:
        now = utcnow()
        payload = page.model_dump()
        payload["estado"] = page.estado.value if isinstance(page.estado, PageState) else page.estado
        if page.method is not None:
            payload["method"] = page.method.value if isinstance(page.method, PageMethod) else page.method
        payload["updated_at"] = now
        raw = mongo.find_one_and_update(
            mongo.pages_col(),
            {"doc_id": page.doc_id, "page_number": page.page_number},
            {"$set": payload},
            upsert=True,
        )
        return PdfPageModel(**_without_mongo_id(raw))

    def get_page(self, doc_id: str, page_number: int) -> Optional[PdfPageModel]:
        raw = mongo.pages_col().find_one({"doc_id": doc_id, "page_number": page_number})
        return PdfPageModel(**_without_mongo_id(raw)) if raw else None

    def list_pages(self, doc_id: str) -> list[PdfPageModel]:
        cur = mongo.pages_col().find({"doc_id": doc_id}).sort("page_number", ASCENDING)
        return [PdfPageModel(**_without_mongo_id(x)) for x in cur]

    def count_pages_by_state(self, doc_id: str) -> dict[str, int]:
        pipeline = [
            {"$match": {"doc_id": doc_id}},
            {"$group": {"_id": "$estado", "n": {"$sum": 1}}},
        ]
        return {row["_id"]: row["n"] for row in mongo.pages_col().aggregate(pipeline)}

    def refresh_document_page_stats(self, doc_id: str) -> PdfDocumentModel:
        pages = self.list_pages(doc_id)
        stats = {
            "pages_text_layer": sum(1 for p in pages if p.method == PageMethod.TEXT_LAYER),
            "pages_ocr": sum(1 for p in pages if p.method == PageMethod.OCR),
            "pages_empty": sum(1 for p in pages if p.method == PageMethod.EMPTY),
            "pages_error": sum(1 for p in pages if p.estado == PageState.ERROR),
            "total_paginas": max((p.page_number for p in pages), default=0) or None,
        }
        updated = self.update_document(doc_id, **stats)
        assert updated is not None
        return updated

    # ─── Jobs ─────────────────────────────────────────────────────

    def enqueue_job(self, doc_id: str, force_reprocess: bool = False) -> PdfJobModel:
        import uuid

        now = utcnow()
        if not force_reprocess:
            active = mongo.jobs_col().find_one(
                {
                    "doc_id": doc_id,
                    "estado": {
                        "$in": [
                            JobState.QUEUED.value,
                            JobState.EXTRACTING.value,
                            JobState.ASSEMBLING.value,
                            JobState.CHUNKING.value,
                            JobState.EMBEDDING.value,
                            JobState.INDEXING.value,
                            JobState.RETRY_WAIT.value,
                        ]
                    },
                }
            )
            if active:
                return PdfJobModel(**_without_mongo_id(active))

        job = {
            "job_id": str(uuid.uuid4()),
            "doc_id": doc_id,
            "estado": JobState.QUEUED.value,
            "locked_by": None,
            "locked_until": None,
            "checkpoint_page": 0,
            "checkpoint_chunk_order": 0,
            "attempts": 0,
            "metrics": {},
            "error": None,
            "created_at": now,
            "updated_at": now,
        }
        mongo.jobs_col().insert_one(job)
        self.update_document(doc_id, estado=DocumentState.QUEUED.value, last_error=None)
        return PdfJobModel(**job)

    def get_job(self, job_id: str) -> Optional[PdfJobModel]:
        raw = mongo.jobs_col().find_one({"job_id": job_id})
        return PdfJobModel(**_without_mongo_id(raw)) if raw else None

    def claim_next_job(self, worker_id: str) -> Optional[PdfJobModel]:
        now = utcnow()
        lease_until = now + timedelta(seconds=Config.PDF_JOB_LEASE_SECONDS)
        raw = mongo.find_one_and_update(
            mongo.jobs_col(),
            {
                "$or": [
                    {"estado": JobState.QUEUED.value},
                    {"estado": JobState.RETRY_WAIT.value, "locked_until": {"$lte": now}},
                    {
                        "estado": {
                            "$in": [
                                JobState.EXTRACTING.value,
                                JobState.ASSEMBLING.value,
                                JobState.CHUNKING.value,
                                JobState.EMBEDDING.value,
                                JobState.INDEXING.value,
                            ]
                        },
                        "locked_until": {"$lte": now},
                    },
                ]
            },
            {
                "$set": {
                    "estado": JobState.EXTRACTING.value,
                    "locked_by": worker_id,
                    "locked_until": lease_until,
                    "updated_at": now,
                },
                "$inc": {"attempts": 1},
            },
            sort=[("created_at", ASCENDING)],
        )
        return PdfJobModel(**_without_mongo_id(raw)) if raw else None

    def heartbeat_job(self, job_id: str, worker_id: str) -> None:
        now = utcnow()
        mongo.jobs_col().update_one(
            {"job_id": job_id, "locked_by": worker_id},
            {
                "$set": {
                    "locked_until": now + timedelta(seconds=Config.PDF_JOB_LEASE_SECONDS),
                    "updated_at": now,
                }
            },
        )

    def update_job(self, job_id: str, **fields) -> Optional[PdfJobModel]:
        fields["updated_at"] = utcnow()
        if "estado" in fields and isinstance(fields["estado"], JobState):
            fields["estado"] = fields["estado"].value
        raw = mongo.find_one_and_update(mongo.jobs_col(), {"job_id": job_id}, {"$set": fields})
        return PdfJobModel(**_without_mongo_id(raw)) if raw else None

    # ─── Texto bruto consolidado ──────────────────────────────────

    def assemble_and_store_raw_text(self, doc_id: str) -> tuple[int, str]:
        pages = self.list_pages(doc_id)
        committed = [p for p in pages if p.estado == PageState.COMMITTED]
        committed.sort(key=lambda p: p.page_number)

        buffer = io.BytesIO()
        hasher = __import__("hashlib").sha256()
        total_len = 0
        for page in committed:
            part = f"{page_separator(page.page_number)}{page.texto or ''}"
            data = part.encode("utf-8")
            buffer.write(data)
            hasher.update(data)
            total_len += len(part)
        buffer.seek(0)
        text_sha = hasher.hexdigest()

        # Conservar id anterior para limpiar GridFS tras verificar la nueva escritura
        prev = self.get_document(doc_id)
        prev_text_id = prev.gridfs_text_id if prev else None

        grid_id = mongo.text_bucket().upload_from_stream(
            f"{doc_id}.txt",
            buffer,
            metadata={"doc_id": doc_id, "texto_sha256": text_sha, "texto_len": total_len},
        )
        self.update_document(
            doc_id,
            gridfs_text_id=str(grid_id),
            texto_len=total_len,
            texto_sha256=text_sha,
        )
        if prev_text_id and prev_text_id != str(grid_id):
            try:
                mongo.text_bucket().delete(ObjectId(prev_text_id))
            except Exception:
                pass
        return total_len, text_sha

    def open_raw_text_stream(self, doc_id: str) -> BinaryIO:
        doc = self.get_document(doc_id)
        if not doc or not doc.gridfs_text_id:
            raise FileNotFoundError(f"Texto bruto no disponible para {doc_id}")
        return mongo.text_bucket().open_download_stream(ObjectId(doc.gridfs_text_id))

    # ─── Chunks ───────────────────────────────────────────────────

    def replace_chunks(self, doc_id: str, chunks: Iterable[PdfChunkModel]) -> int:
        mongo.chunks_col().delete_many({"doc_id": doc_id})
        docs = []
        for ch in chunks:
            payload = ch.model_dump()
            if ch.method is not None:
                payload["method"] = ch.method.value if isinstance(ch.method, PageMethod) else ch.method
            docs.append(payload)
        if docs:
            mongo.chunks_col().insert_many(docs)
        return len(docs)

    def list_chunks(self, doc_id: str) -> list[PdfChunkModel]:
        cur = mongo.chunks_col().find({"doc_id": doc_id}).sort("order", ASCENDING)
        return [PdfChunkModel(**_without_mongo_id(x)) for x in cur]

    def count_chunks(self, doc_id: str) -> int:
        return mongo.chunks_col().count_documents({"doc_id": doc_id})
