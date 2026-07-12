import os
from dotenv import load_dotenv

# Cargar las variables del archivo .env
load_dotenv()
load_dotenv(dotenv_path="src/.env")


class Config:
    # Configuración de Neo4j
    NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
    NEO4J_USERNAME = os.getenv("NEO4J_USERNAME", "neo4j")
    NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "password123")

    # Configuración de Ollama (IA Local)
    OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3")
    OLLAMA_EMBEDDING_MODEL = os.getenv("OLLAMA_EMBEDDING_MODEL", "nomic-embed-text")

    # MongoDB / GridFS
    MONGO_URI = os.getenv(
        "MONGO_URI",
        "mongodb://admin:letrascopio_secret_password@localhost:27017/?authSource=admin",
    )
    MONGO_DB = os.getenv("MONGO_DB", "letrascopio")
    MONGO_GRIDFS_PDF_BUCKET = os.getenv("MONGO_GRIDFS_PDF_BUCKET", "pdf_originals")
    MONGO_GRIDFS_TEXT_BUCKET = os.getenv("MONGO_GRIDFS_TEXT_BUCKET", "pdf_raw_text")

    # PDF ingestion V2
    PDF_INGESTION_V2 = os.getenv("PDF_INGESTION_V2", "true").lower() in {"1", "true", "yes", "on"}
    PDF_WORKER_CONCURRENCY = int(os.getenv("PDF_WORKER_CONCURRENCY", "1"))
    PDF_JOB_LEASE_SECONDS = int(os.getenv("PDF_JOB_LEASE_SECONDS", "120"))
    PDF_WORKER_POLL_SECONDS = float(os.getenv("PDF_WORKER_POLL_SECONDS", "2"))
    OCR_LANG = os.getenv("OCR_LANG", "spa+eng")
    OCR_DPI = int(os.getenv("OCR_DPI", "200"))
    OCR_TIMEOUT_SECONDS = int(os.getenv("OCR_TIMEOUT_SECONDS", "60"))
    OCR_MIN_CHARS = int(os.getenv("OCR_MIN_CHARS", "20"))
    OCR_MIN_WORDS = int(os.getenv("OCR_MIN_WORDS", "3"))
    TESSERACT_CMD = os.getenv("TESSERACT_CMD", "")
    PDF_TEMP_DIR = os.getenv("PDF_TEMP_DIR", "/tmp/pdf_worker")
    CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "1000"))
    CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "200"))
    EMBEDDING_BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))
