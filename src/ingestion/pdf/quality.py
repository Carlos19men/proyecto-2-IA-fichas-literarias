"""Evaluación de calidad de texto por página."""

from __future__ import annotations

import re
import unicodedata

from src.config import Config


_WORD_RE = re.compile(r"\w+", re.UNICODE)


def normalize_for_quality(texto: str) -> str:
    return unicodedata.normalize("NFKC", texto or "")


def is_useful_text(
    texto: str,
    *,
    min_chars: int | None = None,
    min_words: int | None = None,
) -> bool:
    """
    Decide si una página tiene capa textual útil.
    No basta con `if text`: exige longitud, palabras y caracteres imprimibles.
    """
    min_chars = Config.OCR_MIN_CHARS if min_chars is None else min_chars
    min_words = Config.OCR_MIN_WORDS if min_words is None else min_words

    raw = normalize_for_quality(texto)
    stripped = raw.strip()
    if len(stripped) < min_chars:
        return False

    words = _WORD_RE.findall(stripped)
    if len(words) < min_words:
        return False

    printable = sum(1 for c in stripped if c.isprintable() or c.isspace())
    if printable / max(len(stripped), 1) < 0.85:
        return False

    # Texto muy repetitivo suele ser basura de extracción.
    unique_ratio = len(set(words)) / max(len(words), 1)
    if unique_ratio < 0.15 and len(words) > 20:
        return False

    return True
