"""Modelos Pydantic para la ingesta PDF durable."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class PageMethod(str, Enum):
    TEXT_LAYER = "text_layer"
    OCR = "ocr"
    EMPTY = "empty"


class PageState(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMMITTED = "committed"
    ERROR = "error"


class JobState(str, Enum):
    QUEUED = "queued"
    EXTRACTING = "extracting"
    ASSEMBLING = "assembling"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    INDEXING = "indexing"
    COMPLETED = "completed"
    RETRY_WAIT = "retry_wait"
    FAILED = "failed"
    CANCELLED = "cancelled"


class DocumentState(str, Enum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class PdfPageModel(BaseModel):
    doc_id: str
    page_number: int
    estado: PageState = PageState.PENDING
    method: Optional[PageMethod] = None
    texto: str = ""
    texto_len: int = 0
    texto_sha256: Optional[str] = None
    ocr_confidence: Optional[float] = None
    attempt: int = 0
    duration_ms: Optional[int] = None
    error: Optional[str] = None
    updated_at: Optional[datetime] = None


class PdfDocumentModel(BaseModel):
    doc_id: str
    content_sha256: str
    nombre_original: str
    mime: str = "application/pdf"
    size_bytes: int
    gridfs_pdf_id: Optional[str] = None
    total_paginas: Optional[int] = None
    pages_text_layer: int = 0
    pages_ocr: int = 0
    pages_empty: int = 0
    pages_error: int = 0
    gridfs_text_id: Optional[str] = None
    texto_len: int = 0
    texto_sha256: Optional[str] = None
    estado: DocumentState = DocumentState.QUEUED
    extractor_version: str = "pdf-v2.0"
    entity_label: Optional[str] = None
    entity_ficha_id: Optional[str] = None
    entity_link_status: Optional[str] = None  # pending | confirmed | pending_mongo
    last_error: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class PdfJobModel(BaseModel):
    job_id: str
    doc_id: str
    estado: JobState = JobState.QUEUED
    locked_by: Optional[str] = None
    locked_until: Optional[datetime] = None
    checkpoint_page: int = 0
    checkpoint_chunk_order: int = 0
    attempts: int = 0
    metrics: Dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class PdfChunkModel(BaseModel):
    chunk_id: str
    doc_id: str
    order: int
    texto: str
    page_start: int
    page_end: int
    method: Optional[PageMethod] = None
    ocr_confidence: Optional[float] = None
    texto_sha256: str
    embedding: Optional[List[float]] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class UploadPdfResponse(BaseModel):
    doc_id: str
    job_id: str
    status: str
    deduplicated: bool = False
    nombre: str
    size_bytes: int
    total_paginas: Optional[int] = None


class JobStatusResponse(BaseModel):
    job_id: str
    doc_id: str
    status: str
    checkpoint_page: int = 0
    total_paginas: Optional[int] = None
    pages_done: int = 0
    pages_ocr: int = 0
    pages_text_layer: int = 0
    pages_error: int = 0
    n_chunks: int = 0
    progress_pct: float = 0.0
    error: Optional[str] = None
    metrics: Dict[str, Any] = Field(default_factory=dict)


class DocumentStatusResponse(BaseModel):
    doc_id: str
    nombre: str
    status: str
    size_bytes: int
    total_paginas: Optional[int] = None
    pages_text_layer: int = 0
    pages_ocr: int = 0
    pages_empty: int = 0
    pages_error: int = 0
    texto_len: int = 0
    n_chunks: int = 0
    entity_label: Optional[str] = None
    entity_ficha_id: Optional[str] = None
    last_error: Optional[str] = None
