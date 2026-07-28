"""Cliente MongoDB + GridFS para la ingesta PDF V2."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from gridfs import GridFSBucket
from pymongo import ASCENDING, MongoClient, ReturnDocument
from pymongo.collection import Collection
from pymongo.database import Database

from src.config import Config


@lru_cache(maxsize=1)
def get_mongo_client() -> MongoClient:
    return MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=5000)


def get_db() -> Database:
    return get_mongo_client()[Config.MONGO_DB]


def documents_col() -> Collection:
    return get_db()["pdf_documents"]


def pages_col() -> Collection:
    return get_db()["pdf_pages"]


def jobs_col() -> Collection:
    return get_db()["pdf_jobs"]


def chunks_col() -> Collection:
    return get_db()["pdf_chunks"]


def pdf_bucket() -> GridFSBucket:
    return GridFSBucket(get_db(), bucket_name=Config.MONGO_GRIDFS_PDF_BUCKET)


def text_bucket() -> GridFSBucket:
    return GridFSBucket(get_db(), bucket_name=Config.MONGO_GRIDFS_TEXT_BUCKET)


def media_bucket() -> GridFSBucket:
    return GridFSBucket(get_db(), bucket_name=Config.MONGO_GRIDFS_MEDIA_BUCKET)


def media_documents_col() -> Collection:
    return get_db()["media_documents"]


def ensure_indexes() -> None:
    """Crea índices únicos e índices de trabajo de forma idempotente."""
    documents_col().create_index("doc_id", unique=True)
    documents_col().create_index("content_sha256", unique=True)
    documents_col().create_index([("estado", ASCENDING), ("updated_at", ASCENDING)])

    pages_col().create_index([("doc_id", ASCENDING), ("page_number", ASCENDING)], unique=True)
    pages_col().create_index([("doc_id", ASCENDING), ("estado", ASCENDING)])

    jobs_col().create_index("job_id", unique=True)
    jobs_col().create_index([("estado", ASCENDING), ("locked_until", ASCENDING)])
    jobs_col().create_index([("doc_id", ASCENDING), ("created_at", ASCENDING)])

    chunks_col().create_index("chunk_id", unique=True)
    chunks_col().create_index([("doc_id", ASCENDING), ("order", ASCENDING)])

    media_documents_col().create_index("media_id", unique=True)
    media_documents_col().create_index("content_sha256", unique=True)


def ping_mongo() -> bool:
    try:
        get_mongo_client().admin.command("ping")
        return True
    except Exception:
        return False


def find_one_and_update(collection: Collection, filtro: dict, update: dict, **kwargs: Any) -> dict | None:
    return collection.find_one_and_update(
        filtro,
        update,
        return_document=ReturnDocument.AFTER,
        **kwargs,
    )
