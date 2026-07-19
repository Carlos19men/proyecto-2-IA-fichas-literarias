"""
Verifica consistencia MongoDB ↔ Neo4j para documentos PDF (PRO-32).

Uso:
  python scripts/validar_consistencia_mongo_neo4j.py
  python scripts/validar_consistencia_mongo_neo4j.py --doc-id PDF_abc --ficha-id AUTOR_...
  python scripts/validar_consistencia_mongo_neo4j.py --repair   # solo reintenta entity_* Mongo
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import Config
from src.database.connection import db
from src.ingestion.pdf.repository import PdfRepository


def check_doc(repo: PdfRepository, doc_id: str, ficha_id: str | None = None) -> dict:
    report: dict = {"doc_id": doc_id, "ok": True, "issues": [], "stats": {}}
    doc = repo.get_document(doc_id)
    if not doc:
        return {"doc_id": doc_id, "ok": False, "issues": [{"code": "mongo_doc_missing"}]}

    mongo_chunks = repo.list_chunks(doc_id)
    report["stats"]["mongo_chunks"] = len(mongo_chunks)
    report["stats"]["mongo_estado"] = doc.estado.value if hasattr(doc.estado, "value") else doc.estado
    report["stats"]["entity_label"] = doc.entity_label
    report["stats"]["entity_ficha_id"] = doc.entity_ficha_id

    emb_ok = sum(
        1
        for c in mongo_chunks
        if c.embedding and len(c.embedding) == Config.EMBEDDING_DIMENSION
    )
    report["stats"]["mongo_embeddings_ok"] = emb_ok
    if mongo_chunks and emb_ok / len(mongo_chunks) < 0.95:
        report["issues"].append({
            "code": "mongo_embeddings_bajos",
            "ratio": emb_ok / len(mongo_chunks),
        })
        report["ok"] = False

    if not db.driver:
        report["issues"].append({"code": "neo4j_unavailable"})
        report["ok"] = False
        return report

    with db.driver.session() as session:
        rec = session.run(
            """
            MATCH (d:DocumentoPDF {doc_id: $doc_id})
            OPTIONAL MATCH (d)-[:TIENE_CHUNK]->(c:Chunk)
            OPTIONAL MATCH (d)-[:REFERENCIA_A]->(e)
            OPTIONAL MATCH (m:Multimedia {fichaId: $mediaId})-[:REPRESENTA]->(d)
            RETURN
              d.doc_id AS doc_id,
              d.entity_label AS entity_label,
              d.entity_ficha_id AS entity_ficha_id,
              d.entity_link_status AS entity_link_status,
              count(DISTINCT c) AS n_chunks,
              count(DISTINCT e) AS n_refs,
              count(DISTINCT m) AS n_media,
              sum(CASE WHEN c.embedding IS NOT NULL AND size(c.embedding) = $dim THEN 1 ELSE 0 END) AS emb_ok
            """,
            doc_id=doc_id,
            mediaId=f"MEDIA_{doc_id}",
            dim=Config.EMBEDDING_DIMENSION,
        ).single()

        if not rec or not rec["doc_id"]:
            report["issues"].append({"code": "neo4j_doc_missing"})
            report["ok"] = False
            return report

        report["stats"]["neo4j_chunks"] = int(rec["n_chunks"] or 0)
        report["stats"]["neo4j_embeddings_ok"] = int(rec["emb_ok"] or 0)
        report["stats"]["neo4j_refs"] = int(rec["n_refs"] or 0)
        report["stats"]["neo4j_media"] = int(rec["n_media"] or 0)
        report["stats"]["neo4j_entity_ficha_id"] = rec["entity_ficha_id"]
        report["stats"]["entity_link_status"] = rec["entity_link_status"]

        if report["stats"]["mongo_chunks"] != report["stats"]["neo4j_chunks"]:
            report["issues"].append({
                "code": "chunk_count_mismatch",
                "mongo": report["stats"]["mongo_chunks"],
                "neo4j": report["stats"]["neo4j_chunks"],
            })
            report["ok"] = False

        if report["stats"]["neo4j_media"] < 1:
            report["issues"].append({"code": "multimedia_missing"})
            report["ok"] = False

        fid = ficha_id or doc.entity_ficha_id
        if fid and report["stats"]["neo4j_refs"] < 1:
            report["issues"].append({"code": "referencia_a_missing", "ficha_id": fid})
            report["ok"] = False

        if doc.entity_ficha_id and rec["entity_ficha_id"] and doc.entity_ficha_id != rec["entity_ficha_id"]:
            report["issues"].append({
                "code": "entity_ficha_id_mismatch",
                "mongo": doc.entity_ficha_id,
                "neo4j": rec["entity_ficha_id"],
            })
            report["ok"] = False

    return report


def repair_pending_mongo(repo: PdfRepository) -> list:
    """Reintenta persistir entity_* en Mongo cuando Neo4j dice pending_mongo."""
    repaired = []
    if not db.driver:
        return repaired
    with db.driver.session() as session:
        rows = session.run(
            """
            MATCH (d:DocumentoPDF)
            WHERE d.entity_link_status = 'pending_mongo'
              AND d.entity_label IS NOT NULL
              AND d.entity_ficha_id IS NOT NULL
            RETURN d.doc_id AS doc_id, d.entity_label AS label, d.entity_ficha_id AS fid
            """
        )
        from src.ingestion.pdf.neo4j_projection import persist_document_entity_link

        for r in rows:
            persist_document_entity_link(r["doc_id"], r["label"], r["fid"])
            repaired.append(r["doc_id"])
            session.run(
                """
                MATCH (d:DocumentoPDF {doc_id: $doc_id})
                SET d.entity_link_status = 'confirmed'
                """,
                doc_id=r["doc_id"],
            )
    return repaired


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--doc-id", default="")
    parser.add_argument("--ficha-id", default="")
    parser.add_argument("--repair", action="store_true")
    parser.add_argument("--json", dest="json_path", default="")
    args = parser.parse_args()

    repo = PdfRepository()
    out: dict = {"reports": [], "repairs": []}

    if args.repair:
        out["repairs"] = repair_pending_mongo(repo)

    if args.doc_id:
        out["reports"].append(check_doc(repo, args.doc_id, args.ficha_id or None))
    else:
        # Muestra de documentos completed
        from src.database import mongo

        cur = mongo.documents_col().find({"estado": "completed"}).limit(20)
        for raw in cur:
            out["reports"].append(check_doc(repo, raw["doc_id"]))

    out["ok"] = all(r.get("ok") for r in out["reports"]) if out["reports"] else True
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    if args.json_path:
        Path(args.json_path).write_text(
            json.dumps(out, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
