"""Utilidades compartidas de la ingesta PDF."""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Iterable, Tuple


EXTRACTOR_VERSION = "pdf-v2.0"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(texto: str) -> str:
    return hashlib.sha256((texto or "").encode("utf-8")).hexdigest()


def sha256_stream(stream: BinaryIO, chunk_size: int = 1024 * 1024) -> Tuple[str, int]:
    """Calcula SHA-256 y tamaño mientras se lee un stream (sin cargarlo completo)."""
    h = hashlib.sha256()
    total = 0
    while True:
        block = stream.read(chunk_size)
        if not block:
            break
        h.update(block)
        total += len(block)
    stream.seek(0)
    return h.hexdigest(), total


def doc_id_from_sha(content_sha256: str) -> str:
    return f"PDF_{content_sha256}"


def chunk_id_for(doc_id: str, page_start: int, order: int, texto: str) -> str:
    digest = sha256_text(f"{doc_id}|{page_start}|{order}|{texto[:256]}")[:16]
    return f"{doc_id}_p{page_start:04d}_{order:05d}_{digest}"


def page_separator(page_number: int) -> str:
    return f"\n\n----- PAGE {page_number} -----\n\n"


def ensure_temp_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def safe_filename(name: str) -> str:
    base = os.path.basename(name or "documento.pdf")
    cleaned = re.sub(r"[^\w.\- ()áéíóúÁÉÍÓÚñÑ]+", "_", base, flags=re.UNICODE)
    return cleaned[:180] or "documento.pdf"


def is_pdf_magic(header: bytes) -> bool:
    return header.startswith(b"%PDF")


def iter_batches(items: list, size: int) -> Iterable[list]:
    for i in range(0, len(items), size):
        yield items[i : i + size]
