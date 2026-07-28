"""Repositorio MongoDB/GridFS para imágenes JPG/PNG."""

from __future__ import annotations

import io
from typing import BinaryIO, Optional, Tuple

from bson import ObjectId

from src.config import Config
from src.database import mongo
from src.ingestion.media.models import MediaDocumentModel
from src.ingestion.media.utils import media_enlace, media_id_from_sha, safe_image_filename
from src.ingestion.pdf.utils import utcnow


def _without_mongo_id(raw: Optional[dict]) -> Optional[dict]:
    if raw is None:
        return None
    data = dict(raw)
    data.pop("_id", None)
    return data


class MediaRepository:
    def __init__(self) -> None:
        mongo.ensure_indexes()

    def get_by_media_id(self, media_id: str) -> Optional[MediaDocumentModel]:
        raw = mongo.media_documents_col().find_one({"media_id": media_id})
        cleaned = _without_mongo_id(raw)
        return MediaDocumentModel(**cleaned) if cleaned else None

    def get_by_sha(self, content_sha256: str) -> Optional[MediaDocumentModel]:
        raw = mongo.media_documents_col().find_one({"content_sha256": content_sha256})
        cleaned = _without_mongo_id(raw)
        return MediaDocumentModel(**cleaned) if cleaned else None

    def store_image(
        self,
        *,
        filename: str,
        content: bytes,
        content_sha256: str,
        mime: str,
        width: Optional[int],
        height: Optional[int],
    ) -> Tuple[MediaDocumentModel, bool]:
        """
        Guarda bytes en GridFS y crea/reutiliza el documento canónico.
        Retorna (documento, deduplicated).
        """
        existing = self.get_by_sha(content_sha256)
        if existing:
            return existing, True

        media_id = media_id_from_sha(content_sha256)
        nombre = safe_image_filename(filename)
        now = utcnow().isoformat()
        enlace = media_enlace(media_id)

        grid_id = mongo.media_bucket().upload_from_stream(
            nombre,
            io.BytesIO(content),
            metadata={
                "media_id": media_id,
                "content_sha256": content_sha256,
                "mime": mime,
                "width": width,
                "height": height,
                "uploaded_at": now,
            },
        )

        doc = {
            "media_id": media_id,
            "content_sha256": content_sha256,
            "nombre_original": nombre,
            "mime": mime,
            "size_bytes": len(content),
            "width": width,
            "height": height,
            "gridfs_id": str(grid_id),
            "enlace": enlace,
            "created_at": now,
            "updated_at": now,
        }
        mongo.media_documents_col().insert_one(doc)
        return MediaDocumentModel(**doc), False

    def open_stream(self, media_id: str) -> Tuple[BinaryIO, MediaDocumentModel]:
        doc = self.get_by_media_id(media_id)
        if not doc:
            raise KeyError(media_id)
        try:
            oid = ObjectId(doc.gridfs_id)
        except Exception as exc:
            raise FileNotFoundError(media_id) from exc
        try:
            stream = mongo.media_bucket().open_download_stream(oid)
        except Exception as exc:
            raise FileNotFoundError(media_id) from exc
        return stream, doc
