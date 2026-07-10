"""Extracción página a página: capa textual o OCR selectivo."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

import fitz

from src.config import Config
from src.ingestion.pdf.models import PageMethod
from src.ingestion.pdf.ocr import ocr_pixmap_png, render_page_png
from src.ingestion.pdf.quality import is_useful_text
from src.ingestion.pdf.utils import sha256_text

logger = logging.getLogger(__name__)


@dataclass
class PageExtractionResult:
    page_number: int
    texto: str
    method: PageMethod
    texto_sha256: str
    ocr_confidence: Optional[float]
    duration_ms: int
    error: Optional[str] = None


def count_pages(pdf_path: str | Path) -> int:
    doc = fitz.open(str(pdf_path))
    try:
        return len(doc)
    finally:
        doc.close()


def extract_page(pdf_path: str | Path, page_number: int) -> PageExtractionResult:
    """
    Extrae una página 1-based.
    1) intenta capa textual útil
    2) si no, OCR con render PyMuPDF + Tesseract
    """
    started = time.perf_counter()
    doc = fitz.open(str(pdf_path))
    try:
        if page_number < 1 or page_number > len(doc):
            raise IndexError(f"Página fuera de rango: {page_number}")
        page = doc.load_page(page_number - 1)
        text = page.get_text("text", sort=True) or ""
        if is_useful_text(text):
            duration = int((time.perf_counter() - started) * 1000)
            return PageExtractionResult(
                page_number=page_number,
                texto=text,
                method=PageMethod.TEXT_LAYER,
                texto_sha256=sha256_text(text),
                ocr_confidence=None,
                duration_ms=duration,
            )

        try:
            png = render_page_png(page, dpi=Config.OCR_DPI)
            ocr_text, confidence = ocr_pixmap_png(png, lang=Config.OCR_LANG)
            method = PageMethod.OCR if (ocr_text or "").strip() else PageMethod.EMPTY
            duration = int((time.perf_counter() - started) * 1000)
            return PageExtractionResult(
                page_number=page_number,
                texto=ocr_text or "",
                method=method,
                texto_sha256=sha256_text(ocr_text or ""),
                ocr_confidence=confidence,
                duration_ms=duration,
            )
        except Exception as exc:
            duration = int((time.perf_counter() - started) * 1000)
            logger.warning("OCR falló en página %s: %s", page_number, exc)
            return PageExtractionResult(
                page_number=page_number,
                texto="",
                method=PageMethod.EMPTY,
                texto_sha256=sha256_text(""),
                ocr_confidence=None,
                duration_ms=duration,
                error=str(exc),
            )
    finally:
        doc.close()


def iter_pages(pdf_path: str | Path) -> Iterator[PageExtractionResult]:
    total = count_pages(pdf_path)
    for n in range(1, total + 1):
        yield extract_page(pdf_path, n)
