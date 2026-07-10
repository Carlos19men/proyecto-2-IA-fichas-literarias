"""Chunking page-aware para PDFs (preserva citas de página)."""

from __future__ import annotations

from typing import List, Optional

from langchain_text_splitters import RecursiveCharacterTextSplitter

from src.config import Config
from src.ingestion.pdf.models import PageMethod, PdfChunkModel, PdfPageModel
from src.ingestion.pdf.utils import chunk_id_for, sha256_text


def chunk_pages(
    doc_id: str,
    pages: List[PdfPageModel],
    *,
    source_file: str = "",
    chunk_size: Optional[int] = None,
    chunk_overlap: Optional[int] = None,
) -> List[PdfChunkModel]:
    """
    Crea chunks dentro de los límites de cada página para preservar citas.
    No cruza páginas: page_start == page_end siempre.
    """
    chunk_size = chunk_size or Config.CHUNK_SIZE
    chunk_overlap = chunk_overlap or Config.CHUNK_OVERLAP
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        length_function=len,
    )

    chunks: List[PdfChunkModel] = []
    order = 1
    for page in sorted(pages, key=lambda p: p.page_number):
        texto = (page.texto or "").strip()
        if not texto:
            continue
        parts = splitter.split_text(texto) if len(texto) > chunk_size else [texto]
        for part in parts:
            part = part.strip()
            if not part:
                continue
            method = page.method
            if isinstance(method, str):
                try:
                    method = PageMethod(method)
                except ValueError:
                    method = None
            chunks.append(
                PdfChunkModel(
                    chunk_id=chunk_id_for(doc_id, page.page_number, order, part),
                    doc_id=doc_id,
                    order=order,
                    texto=part,
                    page_start=page.page_number,
                    page_end=page.page_number,
                    method=method,
                    ocr_confidence=page.ocr_confidence,
                    texto_sha256=sha256_text(part),
                    embedding=None,
                    metadata={
                        "source_file": source_file,
                        "page": page.page_number,
                        "method": method.value if isinstance(method, PageMethod) else method,
                        "ocr_confidence": page.ocr_confidence,
                    },
                )
            )
            order += 1
    return chunks
