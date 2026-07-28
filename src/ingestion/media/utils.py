"""Utilidades para imágenes durables."""

from __future__ import annotations

import os
import re
from typing import Optional
from urllib.parse import urlparse

from src.config import Config

_EXT_RE = re.compile(r"\.(jpe?g|png)(?:\?|#|$)", re.IGNORECASE)


def media_id_from_sha(content_sha256: str) -> str:
    return f"IMG_{content_sha256}"


def media_enlace(media_id: str) -> str:
    return f"/api/multimedia/{media_id}/archivo"


def safe_image_filename(name: str) -> str:
    base = os.path.basename(name or "imagen.jpg")
    cleaned = re.sub(r"[^\w.\- ()áéíóúÁÉÍÓÚñÑ]+", "_", base, flags=re.UNICODE)
    return cleaned[:180] or "imagen.jpg"


def extension_de_nombre(nombre: str) -> str:
    return os.path.splitext(nombre or "")[1].lstrip(".").lower()


def mime_desde_formato(fmt: Optional[str]) -> Optional[str]:
    if not fmt:
        return None
    key = fmt.upper()
    if key in {"JPEG", "JPG"}:
        return "image/jpeg"
    if key == "PNG":
        return "image/png"
    return None


def extension_permitida(nombre: str) -> bool:
    ext = extension_de_nombre(nombre)
    return ext in set(Config.MEDIA_ALLOWED_EXTENSIONS)


def es_url_imagen_directa(url: str) -> bool:
    """True solo para http(s) cuyo path termina en .jpg/.jpeg/.png (sin SSRF)."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    if not parsed.netloc:
        return False
    path = parsed.path or ""
    return bool(_EXT_RE.search(path))


def es_enlace_media_interno(enlace: str) -> bool:
    if not enlace or not isinstance(enlace, str):
        return False
    return bool(re.match(r"^/api/multimedia/IMG_[a-f0-9]+/archivo$", enlace.strip()))
