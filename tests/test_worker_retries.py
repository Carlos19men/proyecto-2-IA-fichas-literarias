"""Unitarias de política de reintentos del worker PDF."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

from src.config import Config
from src.ingestion.pdf.models import JobState, PdfJobModel
from src.ingestion.pdf.worker import PdfWorker


@patch("src.ingestion.pdf.worker.PdfRepository")
def test_handle_job_failure_retries_then_fails(mock_repo_cls):
    """No requiere Mongo: PdfRepository se mockea en el constructor."""
    repo = MagicMock()
    mock_repo_cls.return_value = repo

    worker = PdfWorker(worker_id="test-worker")
    assert worker.repo is repo

    job = PdfJobModel(job_id="j1", doc_id="d1", attempts=Config.PDF_JOB_MAX_ATTEMPTS - 2)
    repo.get_job.return_value = job

    with patch("src.ingestion.pdf.worker.utcnow") as utc:
        from datetime import datetime, timezone

        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        utc.return_value = now
        worker._handle_job_failure("j1", "d1", RuntimeError("boom"))

    kwargs = repo.update_job.call_args.kwargs
    assert kwargs["estado"] == JobState.RETRY_WAIT
    assert kwargs["attempts"] == Config.PDF_JOB_MAX_ATTEMPTS - 1
    assert kwargs["locked_until"] == now + timedelta(
        seconds=Config.PDF_JOB_RETRY_BACKOFF_SECONDS * (Config.PDF_JOB_MAX_ATTEMPTS - 1)
    )

    # Último intento → FAILED
    job.attempts = Config.PDF_JOB_MAX_ATTEMPTS - 1
    repo.reset_mock()
    repo.get_job.return_value = job
    worker._handle_job_failure("j1", "d1", RuntimeError("boom2"))
    assert repo.update_job.call_args.kwargs["estado"] == JobState.FAILED


def test_config_embedding_and_search_defaults():
    assert Config.EMBEDDING_DIMENSION == 768
    assert Config.EMBEDDING_VERSION
    assert Config.SEARCH_RRF_K >= 1
    assert Config.PDF_JOB_MAX_ATTEMPTS >= 1
