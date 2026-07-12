"""Pruebas unitarias de la ingesta PDF V2 (sin Docker)."""

from __future__ import annotations

import hashlib
import io

import fitz
import pytest

from src.ingestion.pdf.chunking import chunk_pages
from src.ingestion.pdf.models import PageMethod, PageState, PdfPageModel
from src.ingestion.pdf.quality import is_useful_text
from src.ingestion.pdf.utils import (
    chunk_id_for,
    doc_id_from_sha,
    is_pdf_magic,
    page_separator,
    sha256_stream,
    sha256_text,
)


def test_is_useful_text_rejects_empty_and_garbage():
    assert not is_useful_text("")
    assert not is_useful_text("   ")
    assert not is_useful_text("abc")
    assert not is_useful_text("aaaa " * 50)  # muy repetitivo
    assert is_useful_text(
        "Este párrafo tiene suficientes palabras reales para considerarse útil en la página."
    )


def test_sha256_and_doc_id_idempotency():
    data = b"%PDF-1.4 fake content for hash"
    stream = io.BytesIO(data)
    digest, size = sha256_stream(stream)
    assert size == len(data)
    assert digest == hashlib.sha256(data).hexdigest()
    assert doc_id_from_sha(digest) == f"PDF_{digest}"
    # Mismo contenido, distinto "nombre" → mismo doc_id
    assert doc_id_from_sha(digest) == doc_id_from_sha(hashlib.sha256(data).hexdigest())


def test_chunk_id_stable():
    a = chunk_id_for("PDF_abc", 3, 1, "hola mundo")
    b = chunk_id_for("PDF_abc", 3, 1, "hola mundo")
    c = chunk_id_for("PDF_abc", 3, 2, "hola mundo")
    assert a == b
    assert a != c
    assert a.startswith("PDF_abc_p0003_")


def test_page_separator_and_magic():
    assert "PAGE 12" in page_separator(12)
    assert is_pdf_magic(b"%PDF-1.7....")
    assert not is_pdf_magic(b"PK\x03\x04")


def test_chunk_pages_are_page_aware():
    pages = [
        PdfPageModel(
            doc_id="PDF_x",
            page_number=1,
            estado=PageState.COMMITTED,
            method=PageMethod.TEXT_LAYER,
            texto="Primera página con texto suficiente para chunk.",
            texto_len=40,
            texto_sha256=sha256_text("Primera página con texto suficiente para chunk."),
        ),
        PdfPageModel(
            doc_id="PDF_x",
            page_number=2,
            estado=PageState.COMMITTED,
            method=PageMethod.OCR,
            texto="Segunda página OCR con más contenido literario venezolano.",
            texto_len=50,
            texto_sha256=sha256_text("Segunda página OCR con más contenido literario venezolano."),
            ocr_confidence=88.5,
        ),
    ]
    chunks = chunk_pages("PDF_x", pages, source_file="libro.pdf", chunk_size=1000)
    assert len(chunks) == 2
    assert chunks[0].page_start == 1 and chunks[0].page_end == 1
    assert chunks[1].page_start == 2 and chunks[1].method == PageMethod.OCR
    assert chunks[0].chunk_id != chunks[1].chunk_id


def test_extract_text_layer_page(tmp_path):
    """PDF digital de una página: capa textual útil, sin OCR."""
    from src.ingestion.pdf.extractor import extract_page, count_pages

    pdf_path = tmp_path / "digital.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "Ramón Isidro Montes nació en Ciudad Bolívar y escribió poesía guayanesa.",
        fontsize=12,
    )
    doc.save(pdf_path)
    doc.close()

    assert count_pages(pdf_path) == 1
    result = extract_page(pdf_path, 1)
    assert result.method == PageMethod.TEXT_LAYER
    assert "Montes" in result.texto
    assert result.texto_sha256 == sha256_text(result.texto)


def test_assemble_page_order_checksum():
    from src.ingestion.pdf.utils import page_separator

    pages = [
        (1, "uno"),
        (2, "dos"),
        (3, "tres"),
    ]
    parts = [f"{page_separator(n)}{t}" for n, t in pages]
    full = "".join(parts)
    assert full.index("uno") < full.index("dos") < full.index("tres")
    assert sha256_text(full) == hashlib.sha256(full.encode("utf-8")).hexdigest()


@pytest.mark.parametrize(
    "estado,expected",
    [
        ("queued", True),
        ("extracting", True),
        ("completed", False),
        ("failed", False),
    ],
)
def test_job_active_states(estado, expected):
    from src.ingestion.pdf.models import JobState

    active = {
        JobState.QUEUED.value,
        JobState.EXTRACTING.value,
        JobState.ASSEMBLING.value,
        JobState.CHUNKING.value,
        JobState.EMBEDDING.value,
        JobState.INDEXING.value,
        JobState.RETRY_WAIT.value,
    }
    assert (estado in active) is expected


def test_chunk_pages_scales_to_1000_without_crossing_pages():
    """Simula 1000 páginas: chunks page-aware y IDs estables (sin OCR real)."""
    pages = [
        PdfPageModel(
            doc_id="PDF_big",
            page_number=n,
            estado=PageState.COMMITTED,
            method=PageMethod.TEXT_LAYER if n % 2 else PageMethod.OCR,
            texto=f"Contenido literario de la página {n} con palabras suficientes.",
            texto_len=60,
            texto_sha256=sha256_text(f"Contenido literario de la página {n} con palabras suficientes."),
        )
        for n in range(1, 1001)
    ]
    chunks = chunk_pages("PDF_big", pages, source_file="grande.pdf", chunk_size=1000)
    assert len(chunks) == 1000
    assert chunks[0].page_start == 1
    assert chunks[999].page_start == 1000
    assert chunks[999].page_end == 1000
    assert len({c.chunk_id for c in chunks}) == 1000
