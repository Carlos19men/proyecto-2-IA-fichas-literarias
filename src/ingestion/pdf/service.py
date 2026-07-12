"""Servicio de alto nivel para ingesta PDF V2 (API / CLI / pipeline)."""

from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import BinaryIO, Optional, Union

from src.config import Config
from src.ingestion.pdf.models import (
    DocumentStatusResponse,
    JobState,
    JobStatusResponse,
    PageState,
    UploadPdfResponse,
)
from src.ingestion.pdf.repository import PdfRepository
from src.ingestion.pdf.utils import is_pdf_magic

logger = logging.getLogger(__name__)


class PdfIngestionService:
    def __init__(self, repo: Optional[PdfRepository] = None) -> None:
        self.repo = repo or PdfRepository()

    def ingest_stream(
        self,
        *,
        filename: str,
        stream: BinaryIO,
        mime: str = "application/pdf",
        entity_label: Optional[str] = None,
        entity_ficha_id: Optional[str] = None,
    ) -> UploadPdfResponse:
        header = stream.read(5)
        stream.seek(0)
        if not is_pdf_magic(header):
            raise ValueError("El archivo no parece un PDF válido (firma %PDF ausente).")

        doc, dedup, job_id = self.repo.create_or_get_document(
            filename=filename,
            stream=stream,
            mime=mime,
            entity_label=entity_label,
            entity_ficha_id=entity_ficha_id,
        )
        job = self.repo.get_job(job_id)
        return UploadPdfResponse(
            doc_id=doc.doc_id,
            job_id=job_id,
            status=(job.estado.value if job else doc.estado.value),
            deduplicated=dedup,
            nombre=doc.nombre_original,
            size_bytes=doc.size_bytes,
            total_paginas=doc.total_paginas,
        )

    def ingest_bytes(
        self,
        *,
        filename: str,
        content: bytes,
        mime: str = "application/pdf",
        entity_label: Optional[str] = None,
        entity_ficha_id: Optional[str] = None,
    ) -> UploadPdfResponse:
        return self.ingest_stream(
            filename=filename,
            stream=io.BytesIO(content),
            mime=mime,
            entity_label=entity_label,
            entity_ficha_id=entity_ficha_id,
        )

    def ingest_path(
        self,
        path: Union[str, Path],
        *,
        entity_label: Optional[str] = None,
        entity_ficha_id: Optional[str] = None,
    ) -> UploadPdfResponse:
        p = Path(path)
        with open(p, "rb") as fh:
            return self.ingest_stream(
                filename=p.name,
                stream=fh,
                entity_label=entity_label,
                entity_ficha_id=entity_ficha_id,
            )

    def get_job_status(self, job_id: str) -> JobStatusResponse:
        job = self.repo.get_job(job_id)
        if not job:
            raise KeyError(f"Job no encontrado: {job_id}")
        doc = self.repo.get_document(job.doc_id)
        pages = self.repo.list_pages(job.doc_id)
        done = sum(1 for p in pages if p.estado == PageState.COMMITTED)
        total = (doc.total_paginas if doc else None) or max((p.page_number for p in pages), default=0) or None
        n_chunks = self.repo.count_chunks(job.doc_id)
        progress = 0.0
        if total:
            # Extracción ~70%, resto de fases ~30%
            if job.estado == JobState.COMPLETED:
                progress = 100.0
            elif job.estado in {JobState.ASSEMBLING, JobState.CHUNKING}:
                progress = 70.0 + 10.0
            elif job.estado == JobState.EMBEDDING:
                progress = 85.0
            elif job.estado == JobState.INDEXING:
                progress = 95.0
            else:
                progress = min(70.0, (done / total) * 70.0)
        return JobStatusResponse(
            job_id=job.job_id,
            doc_id=job.doc_id,
            status=job.estado.value if hasattr(job.estado, "value") else str(job.estado),
            checkpoint_page=job.checkpoint_page,
            total_paginas=total,
            pages_done=done,
            pages_ocr=(doc.pages_ocr if doc else 0),
            pages_text_layer=(doc.pages_text_layer if doc else 0),
            pages_error=(doc.pages_error if doc else 0),
            n_chunks=n_chunks,
            progress_pct=round(progress, 1),
            error=job.error,
            metrics=job.metrics or {},
        )

    def get_document_status(self, doc_id: str) -> DocumentStatusResponse:
        doc = self.repo.get_document(doc_id)
        if not doc:
            raise KeyError(f"Documento no encontrado: {doc_id}")
        return DocumentStatusResponse(
            doc_id=doc.doc_id,
            nombre=doc.nombre_original,
            status=doc.estado.value if hasattr(doc.estado, "value") else str(doc.estado),
            size_bytes=doc.size_bytes,
            total_paginas=doc.total_paginas,
            pages_text_layer=doc.pages_text_layer,
            pages_ocr=doc.pages_ocr,
            pages_empty=doc.pages_empty,
            pages_error=doc.pages_error,
            texto_len=doc.texto_len,
            n_chunks=self.repo.count_chunks(doc_id),
            entity_label=doc.entity_label,
            entity_ficha_id=doc.entity_ficha_id,
            last_error=doc.last_error,
        )

    def retry_job(self, job_id: str) -> UploadPdfResponse:
        job = self.repo.get_job(job_id)
        if not job:
            raise KeyError(f"Job no encontrado: {job_id}")
        doc = self.repo.get_document(job.doc_id)
        if not doc:
            raise KeyError(f"Documento no encontrado: {job.doc_id}")
        new_job = self.repo.enqueue_job(job.doc_id, force_reprocess=True)
        return UploadPdfResponse(
            doc_id=doc.doc_id,
            job_id=new_job.job_id,
            status=new_job.estado.value,
            deduplicated=True,
            nombre=doc.nombre_original,
            size_bytes=doc.size_bytes,
            total_paginas=doc.total_paginas,
        )

    def text_for_ficha(self, doc_id: str, max_chars: int) -> Optional[str]:
        """
        Devuelve texto consolidado solo si cabe en el límite del LLM de fichas.
        Nunca trunca: si supera el límite, retorna None.
        """
        doc = self.repo.get_document(doc_id)
        if not doc or not doc.gridfs_text_id:
            return None
        if doc.texto_len and doc.texto_len > max_chars:
            return None
        stream = self.repo.open_raw_text_stream(doc_id)
        try:
            data = stream.read()
        finally:
            stream.close()
        texto = data.decode("utf-8", errors="replace")
        if len(texto) > max_chars:
            return None
        return texto

    @staticmethod
    def v2_enabled() -> bool:
        return bool(Config.PDF_INGESTION_V2)
