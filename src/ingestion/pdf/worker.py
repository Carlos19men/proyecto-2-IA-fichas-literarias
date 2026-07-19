"""
Worker durable de ingesta PDF.

Uso:
  python -m src.ingestion.pdf.worker
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import time
import traceback
import uuid
from pathlib import Path
from typing import Optional

from src.config import Config
from src.database import mongo
from src.ingestion.embeddings import generar_embeddings_batch
from src.ingestion.pdf.chunking import chunk_pages
from src.ingestion.pdf.extractor import count_pages, extract_page
from src.ingestion.pdf.models import (
    DocumentState,
    JobState,
    PageState,
    PdfPageModel,
)
from src.ingestion.pdf.neo4j_projection import index_document_in_neo4j
from src.ingestion.pdf.repository import PdfRepository
from src.ingestion.pdf.utils import EXTRACTOR_VERSION, ensure_temp_dir, iter_batches, utcnow

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [pdf-worker] %(message)s",
)
logger = logging.getLogger("pdf-worker")

_STOP = False


def _handle_signal(signum, _frame) -> None:
    global _STOP
    logger.info("Señal %s recibida; deteniendo tras el job actual…", signum)
    _STOP = True


def _worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


class PdfWorker:
    def __init__(self, worker_id: Optional[str] = None) -> None:
        self.worker_id = worker_id or _worker_id()
        self.repo = PdfRepository()
        ensure_temp_dir(Config.PDF_TEMP_DIR)

    def run_forever(self) -> None:
        logger.info(
            "Worker iniciado id=%s concurrency=%s lease=%ss",
            self.worker_id,
            Config.PDF_WORKER_CONCURRENCY,
            Config.PDF_JOB_LEASE_SECONDS,
        )
        mongo.ensure_indexes()
        while not _STOP:
            job = self.repo.claim_next_job(self.worker_id)
            if not job:
                time.sleep(Config.PDF_WORKER_POLL_SECONDS)
                continue
            try:
                self.process_job(job.job_id)
            except Exception as exc:
                logger.error("Job %s falló: %s\n%s", job.job_id, exc, traceback.format_exc())
                self._handle_job_failure(job.job_id, job.doc_id, exc)

    def _handle_job_failure(self, job_id: str, doc_id: str, exc: Exception) -> None:
        job = self.repo.get_job(job_id)
        attempts = (job.attempts if job else 0) + 1
        max_attempts = Config.PDF_JOB_MAX_ATTEMPTS
        backoff = Config.PDF_JOB_RETRY_BACKOFF_SECONDS * min(attempts, 8)
        from datetime import timedelta

        if attempts >= max_attempts:
            self.repo.update_job(
                job_id,
                estado=JobState.FAILED,
                attempts=attempts,
                error=str(exc)[:2000],
                locked_by=None,
                locked_until=None,
            )
            self.repo.update_document(
                doc_id,
                estado=DocumentState.FAILED,
                last_error=f"Fallido tras {attempts} intentos: {exc}"[:2000],
            )
            logger.error("Job %s marcado FAILED tras %s intentos", job_id, attempts)
            return

        locked_until = utcnow() + timedelta(seconds=backoff)
        self.repo.update_job(
            job_id,
            estado=JobState.RETRY_WAIT,
            attempts=attempts,
            error=str(exc)[:2000],
            locked_by=None,
            locked_until=locked_until,
        )
        self.repo.update_document(
            doc_id,
            estado=DocumentState.FAILED,
            last_error=str(exc)[:2000],
        )
        logger.warning(
            "Job %s en RETRY_WAIT intento %s/%s backoff=%ss",
            job_id,
            attempts,
            max_attempts,
            backoff,
        )

    def process_job(self, job_id: str) -> None:
        job = self.repo.get_job(job_id)
        if not job:
            return
        doc = self.repo.get_document(job.doc_id)
        if not doc:
            raise RuntimeError(f"Documento ausente para job {job_id}")

        self.repo.update_document(doc.doc_id, estado=DocumentState.PROCESSING, last_error=None)
        pdf_path = self.repo.download_pdf_to_temp(doc.doc_id)
        try:
            total = count_pages(pdf_path)
            self.repo.update_document(doc.doc_id, total_paginas=total)
            self.repo.update_job(job_id, estado=JobState.EXTRACTING, metrics={"total_paginas": total})

            self._extract_pages(job_id, doc.doc_id, pdf_path, total)

            self.repo.heartbeat_job(job_id, self.worker_id)
            self.repo.update_job(job_id, estado=JobState.ASSEMBLING)
            texto_len, texto_sha = self.repo.assemble_and_store_raw_text(doc.doc_id)
            self._verify_assembly(doc.doc_id, total, texto_len, texto_sha)

            self.repo.heartbeat_job(job_id, self.worker_id)
            self.repo.update_job(job_id, estado=JobState.CHUNKING)
            pages = [p for p in self.repo.list_pages(doc.doc_id) if p.estado == PageState.COMMITTED]
            chunks = chunk_pages(doc.doc_id, pages, source_file=doc.nombre_original)
            # Reanudar embeddings desde checkpoint_chunk_order si ya hay chunks
            existing = {c.order: c for c in self.repo.list_chunks(doc.doc_id)}
            for ch in chunks:
                prev = existing.get(ch.order)
                if prev and prev.embedding and prev.texto_sha256 == ch.texto_sha256:
                    ch.embedding = prev.embedding
            self.repo.replace_chunks(doc.doc_id, chunks)

            self.repo.heartbeat_job(job_id, self.worker_id)
            self.repo.update_job(job_id, estado=JobState.EMBEDDING)
            chunks = self._embed_chunks(job_id, doc.doc_id, chunks)
            missing = sum(1 for c in chunks if not c.embedding)
            if chunks and missing == len(chunks):
                raise RuntimeError(
                    f"Embeddings obligatorios ausentes para todos los chunks de {doc.doc_id}"
                )
            if missing:
                logger.warning(
                    "doc=%s: %s/%s chunks sin embedding; se indexará con advertencia",
                    doc.doc_id,
                    missing,
                    len(chunks),
                )

            self.repo.heartbeat_job(job_id, self.worker_id)
            self.repo.update_job(job_id, estado=JobState.INDEXING)
            doc = self.repo.refresh_document_page_stats(doc.doc_id)
            doc = self.repo.get_document(doc.doc_id)
            assert doc is not None
            result = index_document_in_neo4j(
                doc,
                chunks,
                entity_label=doc.entity_label,
                entity_ficha_id=doc.entity_ficha_id,
            )

            metrics = {
                "total_paginas": total,
                "texto_len": texto_len,
                "texto_sha256": texto_sha,
                "n_chunks": len(chunks),
                "neo4j_chunks": result.get("n_chunks"),
                "media_id": result.get("media_id"),
                "extractor_version": EXTRACTOR_VERSION,
                "completed_at": utcnow().isoformat(),
            }
            self.repo.update_job(
                job_id,
                estado=JobState.COMPLETED,
                checkpoint_page=total,
                checkpoint_chunk_order=len(chunks),
                error=None,
                metrics=metrics,
                locked_by=None,
                locked_until=None,
            )
            self.repo.update_document(doc.doc_id, estado=DocumentState.COMPLETED, last_error=None)
            logger.info(
                "Job %s completado doc=%s pages=%s chunks=%s",
                job_id,
                doc.doc_id,
                total,
                len(chunks),
            )
        finally:
            try:
                Path(pdf_path).unlink(missing_ok=True)
            except Exception:
                pass

    def _extract_pages(self, job_id: str, doc_id: str, pdf_path: Path, total: int) -> None:
        for page_number in range(1, total + 1):
            if _STOP:
                raise RuntimeError("Worker detenido durante extracción")

            existing = self.repo.get_page(doc_id, page_number)
            if (
                existing
                and existing.estado == PageState.COMMITTED
                and existing.texto_sha256
            ):
                self.repo.update_job(job_id, checkpoint_page=page_number)
                continue

            self.repo.upsert_page(
                PdfPageModel(
                    doc_id=doc_id,
                    page_number=page_number,
                    estado=PageState.PROCESSING,
                    attempt=(existing.attempt + 1) if existing else 1,
                )
            )
            self.repo.heartbeat_job(job_id, self.worker_id)

            result = None
            last_err: Optional[str] = None
            for attempt in range(1, 4):
                try:
                    result = extract_page(pdf_path, page_number)
                    break
                except Exception as exc:
                    last_err = str(exc)
                    sleep_s = min(2 ** attempt, 8)
                    logger.warning(
                        "Página %s intento %s falló: %s; backoff %ss",
                        page_number,
                        attempt,
                        exc,
                        sleep_s,
                    )
                    time.sleep(sleep_s)

            if result is None:
                self.repo.upsert_page(
                    PdfPageModel(
                        doc_id=doc_id,
                        page_number=page_number,
                        estado=PageState.ERROR,
                        texto="",
                        texto_len=0,
                        error=last_err or "extracción fallida",
                        attempt=3,
                    )
                )
                # Página en error no bloquea el resto; se cuenta y se continúa.
                self.repo.update_job(job_id, checkpoint_page=page_number)
                continue

            committed = self.repo.upsert_page(
                PdfPageModel(
                    doc_id=doc_id,
                    page_number=page_number,
                    estado=PageState.COMMITTED,
                    method=result.method,
                    texto=result.texto,
                    texto_len=len(result.texto or ""),
                    texto_sha256=result.texto_sha256,
                    ocr_confidence=result.ocr_confidence,
                    attempt=(existing.attempt + 1) if existing else 1,
                    duration_ms=result.duration_ms,
                    error=result.error,
                )
            )
            # Verificar lectura post-escritura
            reread = self.repo.get_page(doc_id, page_number)
            if not reread or reread.texto_sha256 != committed.texto_sha256:
                raise RuntimeError(f"Checksum de página {page_number} no coincide tras commit")

            self.repo.update_job(job_id, checkpoint_page=page_number)
            if page_number % 10 == 0 or page_number == total:
                self.repo.refresh_document_page_stats(doc_id)
                logger.info("doc=%s página %s/%s method=%s", doc_id, page_number, total, result.method)

        self.repo.refresh_document_page_stats(doc_id)

    def _verify_assembly(self, doc_id: str, total: int, texto_len: int, texto_sha: str) -> None:
        pages = self.repo.list_pages(doc_id)
        terminal = [p for p in pages if p.estado in {PageState.COMMITTED, PageState.ERROR}]
        if len(terminal) != total:
            raise RuntimeError(
                f"Páginas terminales ({len(terminal)}) != total esperado ({total})"
            )
        processing = [p for p in pages if p.estado == PageState.PROCESSING]
        if processing:
            raise RuntimeError(f"Quedan páginas en processing: {[p.page_number for p in processing]}")
        doc = self.repo.get_document(doc_id)
        if not doc or doc.texto_sha256 != texto_sha or doc.texto_len != texto_len:
            raise RuntimeError("Verificación de texto bruto consolidado falló")

    def _embed_chunks(self, job_id: str, doc_id: str, chunks: list) -> list:
        pending_idx = [i for i, c in enumerate(chunks) if not c.embedding]
        batch_size = Config.EMBEDDING_BATCH_SIZE
        done_order = 0
        for batch_indices in iter_batches(pending_idx, batch_size):
            textos = [chunks[i].texto for i in batch_indices]
            vectors = generar_embeddings_batch(textos)
            for i, vec in zip(batch_indices, vectors):
                chunks[i].embedding = vec
                done_order = max(done_order, chunks[i].order)
            self.repo.replace_chunks(doc_id, chunks)
            self.repo.update_job(job_id, checkpoint_chunk_order=done_order)
            self.repo.heartbeat_job(job_id, self.worker_id)
            logger.info(
                "Embeddings doc=%s lote hasta order=%s (%s pendientes restantes)",
                doc_id,
                done_order,
                sum(1 for c in chunks if not c.embedding),
            )
        return chunks


def main() -> None:
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    PdfWorker().run_forever()


if __name__ == "__main__":
    main()
