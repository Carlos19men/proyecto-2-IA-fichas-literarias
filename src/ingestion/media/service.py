"""Servicio de validación e ingesta de imágenes JPG/PNG."""

from __future__ import annotations

import io
from typing import Optional, Tuple

from PIL import Image, UnidentifiedImageError

from src.config import Config
from src.ingestion.media.models import MediaDocumentModel, MediaUploadResponse
from src.ingestion.media.repository import MediaRepository
from src.ingestion.media.utils import (
    extension_permitida,
    mime_desde_formato,
    safe_image_filename,
)
from src.ingestion.pdf.utils import sha256_bytes


class MediaValidationError(ValueError):
    """Error de validación de imagen (extensión, MIME, tamaño, corrupción)."""


class MediaIngestionService:
    def __init__(self, repo: Optional[MediaRepository] = None) -> None:
        self.repo = repo or MediaRepository()

    def validate_image_bytes(self, filename: str, content: bytes) -> Tuple[str, Optional[int], Optional[int]]:
        """
        Valida extensión, tamaño, MIME real (Pillow) y dimensiones.
        Retorna (mime, width, height).
        """
        if not content:
            raise MediaValidationError("El archivo está vacío.")
        if len(content) > Config.MEDIA_MAX_BYTES:
            raise MediaValidationError(
                f"La imagen supera el tamaño máximo ({Config.MEDIA_MAX_BYTES} bytes)."
            )
        if not extension_permitida(filename):
            allowed = ", ".join(Config.MEDIA_ALLOWED_EXTENSIONS)
            raise MediaValidationError(f"Extensión no permitida. Usa: {allowed}.")

        try:
            with Image.open(io.BytesIO(content)) as img:
                img.verify()
            with Image.open(io.BytesIO(content)) as img:
                width, height = img.size
                mime = mime_desde_formato(img.format)
        except UnidentifiedImageError as exc:
            raise MediaValidationError("Archivo de imagen corrupto o no reconocido.") from exc
        except Exception as exc:
            raise MediaValidationError(f"No se pudo leer la imagen: {exc}") from exc

        if mime not in set(Config.MEDIA_ALLOWED_MIME):
            raise MediaValidationError(
                f"MIME no permitido ({mime}). Solo se aceptan: {', '.join(Config.MEDIA_ALLOWED_MIME)}."
            )
        if width and height and (width * height) > Config.MEDIA_MAX_PIXELS:
            raise MediaValidationError(
                f"La imagen es demasiado grande ({width}x{height} px)."
            )
        return mime, width, height

    def ingest_bytes(self, *, filename: str, content: bytes) -> MediaUploadResponse:
        mime, width, height = self.validate_image_bytes(filename, content)
        digest = sha256_bytes(content)
        doc, dedup = self.repo.store_image(
            filename=filename,
            content=content,
            content_sha256=digest,
            mime=mime,
            width=width,
            height=height,
        )
        return MediaUploadResponse(
            media_id=doc.media_id,
            nombre=doc.nombre_original or safe_image_filename(filename),
            mime_type=doc.mime,
            width=doc.width,
            height=doc.height,
            size_bytes=doc.size_bytes,
            enlace=doc.enlace,
            deduplicated=dedup,
        )

    def get_document(self, media_id: str) -> MediaDocumentModel:
        doc = self.repo.get_by_media_id(media_id)
        if not doc:
            raise KeyError(media_id)
        return doc

    def open_stream(self, media_id: str):
        return self.repo.open_stream(media_id)
