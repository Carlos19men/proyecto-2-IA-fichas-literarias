"""Normalización de texto para comparar menciones (nombres/títulos)."""

from __future__ import annotations

import re
import unicodedata


_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_SPACE_RE = re.compile(r"\s+")


def quitar_tildes(texto: str) -> str:
    if not texto:
        return ""
    nfkd = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def normalizar_texto(texto: str) -> str:
    """Minúsculas, sin tildes, sin puntuación, espacios colapsados."""
    t = quitar_tildes((texto or "").lower())
    t = _PUNCT_RE.sub(" ", t)
    t = _SPACE_RE.sub(" ", t).strip()
    return t


def tokens(texto: str) -> list[str]:
    return [tok for tok in normalizar_texto(texto).split(" ") if tok]


def solapamiento_tokens(a: str, b: str) -> float:
    """Jaccard simple entre conjuntos de tokens (0..1)."""
    ta, tb = set(tokens(a)), set(tokens(b))
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    union = len(ta | tb)
    return inter / union if union else 0.0


def contiene_mencion(haystack: str, needle: str, *, min_token_overlap: float = 0.6) -> bool:
    """True si needle aparece en haystack (subcadena normalizada o overlap alto)."""
    h = normalizar_texto(haystack)
    n = normalizar_texto(needle)
    if not h or not n:
        return False
    if n in h or h in n:
        return True
    return solapamiento_tokens(h, n) >= min_token_overlap


def etiqueta_nodo(tipo: str, nodo: dict) -> str:
    if tipo == "Autor":
        return (
            nodo.get("nombre_completo")
            or f"{nodo.get('nombres', '')} {nodo.get('apellidos', '')}".strip()
            or ""
        )
    return nodo.get("titulo") or nodo.get("nombre") or nodo.get("nombre_completo") or ""


def normalizar_respuesta_listas(texto: str) -> str:
    """
    Asegura saltos de línea antes de viñetas cuando el LLM las emite en un párrafo.
    """
    if not texto:
        return texto or ""
    t = texto.replace("\r\n", "\n")
    t = re.sub(r"([^\n])[ \t]*[•●][ \t]*", r"\1\n• ", t)
    t = re.sub(r"\n[•●][ \t]+", "\n• ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()
