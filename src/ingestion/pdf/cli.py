"""
CLI de ingesta PDF V2.

Uso:
  python -m src.ingestion.pdf.cli ingest ruta/archivo.pdf
  python -m src.ingestion.pdf.cli status DOC_ID
  python -m src.ingestion.pdf.cli retry JOB_ID
  python -m src.ingestion.pdf.cli backfill /ruta/a/pdfs
  python -m src.ingestion.pdf.cli wait JOB_ID [--timeout 600]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from src.ingestion.pdf.service import PdfIngestionService


def cmd_ingest(args: argparse.Namespace) -> int:
    path = Path(args.path)
    if not path.exists():
        print(f"No existe: {path}", file=sys.stderr)
        return 1
    svc = PdfIngestionService()
    resp = svc.ingest_path(path)
    print(json.dumps(resp.model_dump(), indent=2, ensure_ascii=False))
    if args.wait:
        return _wait(svc, resp.job_id, args.timeout)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    svc = PdfIngestionService()
    try:
        if args.id.startswith("PDF_"):
            data = svc.get_document_status(args.id)
        else:
            data = svc.get_job_status(args.id)
    except KeyError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(data.model_dump(), indent=2, ensure_ascii=False, default=str))
    return 0


def cmd_retry(args: argparse.Namespace) -> int:
    svc = PdfIngestionService()
    try:
        resp = svc.retry_job(args.job_id)
    except KeyError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(resp.model_dump(), indent=2, ensure_ascii=False))
    return 0


def cmd_backfill(args: argparse.Namespace) -> int:
    root = Path(args.path)
    if not root.exists():
        print(f"No existe: {root}", file=sys.stderr)
        return 1
    svc = PdfIngestionService()
    pdfs = sorted(root.rglob("*.pdf")) if root.is_dir() else [root]
    ok = 0
    for pdf in pdfs:
        try:
            resp = svc.ingest_path(pdf)
            print(f"[OK] {pdf.name} -> doc={resp.doc_id} job={resp.job_id} dedup={resp.deduplicated}")
            ok += 1
        except Exception as exc:
            print(f"[ERR] {pdf}: {exc}", file=sys.stderr)
    print(f"Encolados: {ok}/{len(pdfs)}")
    return 0 if ok == len(pdfs) else 2


def _wait(svc: PdfIngestionService, job_id: str, timeout: int) -> int:
    started = time.time()
    while time.time() - started < timeout:
        st = svc.get_job_status(job_id)
        print(
            f"status={st.status} progress={st.progress_pct}% "
            f"pages={st.pages_done}/{st.total_paginas} chunks={st.n_chunks}"
        )
        if st.status == "completed":
            return 0
        if st.status == "failed":
            print(st.error or "failed", file=sys.stderr)
            return 3
        time.sleep(2)
    print("Timeout esperando job", file=sys.stderr)
    return 4


def cmd_wait(args: argparse.Namespace) -> int:
    return _wait(PdfIngestionService(), args.job_id, args.timeout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CLI ingesta PDF durable V2")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ingest = sub.add_parser("ingest", help="Sube e encola un PDF")
    p_ingest.add_argument("path")
    p_ingest.add_argument("--wait", action="store_true")
    p_ingest.add_argument("--timeout", type=int, default=600)
    p_ingest.set_defaults(func=cmd_ingest)

    p_status = sub.add_parser("status", help="Estado de doc_id o job_id")
    p_status.add_argument("id")
    p_status.set_defaults(func=cmd_status)

    p_retry = sub.add_parser("retry", help="Reencola un job")
    p_retry.add_argument("job_id")
    p_retry.set_defaults(func=cmd_retry)

    p_bf = sub.add_parser("backfill", help="Encola PDFs de un directorio")
    p_bf.add_argument("path")
    p_bf.set_defaults(func=cmd_backfill)

    p_wait = sub.add_parser("wait", help="Espera a que un job termine")
    p_wait.add_argument("job_id")
    p_wait.add_argument("--timeout", type=int, default=600)
    p_wait.set_defaults(func=cmd_wait)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
