"""Modelos Pydantic para imágenes durables."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class MediaDocumentModel(BaseModel):
    media_id: str
    content_sha256: str
    nombre_original: str
    mime: str
    size_bytes: int
    width: Optional[int] = None
    height: Optional[int] = None
    gridfs_id: str
    enlace: str
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class MediaUploadResponse(BaseModel):
    media_id: str
    nombre: str
    mime_type: str
    width: Optional[int] = None
    height: Optional[int] = None
    size_bytes: int
    enlace: str
    deduplicated: bool = False
