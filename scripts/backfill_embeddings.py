"""
Backfill / re-embedding versionado de nodos Neo4j (PRO-32).

Reconstruye textos canónicos y regenera vectores con prefijos nomic.
Por defecto dry-run: solo cuenta nodos que necesitan update.

Uso:
  python scripts/backfill_embeddings.py --dry-run
  python scripts/backfill_embeddings.py --apply --labels Autor,Obra,Chunk --limit 50
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import Config
from src.database.connection import db
from src.ingestion.embeddings import (
    generar_embedding,
    generar_embeddings_batch,
    embedding_meta,
)


def needs_update(node: dict) -> bool:
    emb = node.get("embedding")
    if not emb or len(emb) != Config.EMBEDDING_DIMENSION:
        return True
    return node.get("embedding_version") != Config.EMBEDDING_VERSION


def texto_from_node(label: str, n: dict) -> str:
    if label == "Autor":
        return " ".join(
            p
            for p in [
                n.get("nombre_completo") or f"{n.get('nombres','')} {n.get('apellidos','')}".strip(),
                n.get("seudonimo") or "",
                n.get("tematica_principal") or "",
                n.get("actividad_relevante") or "",
                n.get("contexto_vivio") or "",
            ]
            if p
        )
    if label == "Obra":
        return " ".join(p for p in [n.get("titulo"), n.get("genero"), n.get("descripcion")] if p)
    if label == "Critica":
        return " ".join(
            p
            for p in [n.get("titulo"), n.get("autor_critica"), n.get("descripcion_resumen")]
            if p
        )
    if label == "Chunk":
        return n.get("texto") or ""
    if label == "Multimedia":
        return " ".join(
            p for p in [n.get("tipo"), n.get("nombre"), n.get("restriccion"), n.get("doc_id")] if p
        )
    if label == "MitoLeyenda":
        return " ".join(
            p
            for p in [n.get("titulo"), n.get("comunidad_creadora"), n.get("tema_principal"), n.get("descripcion")]
            if p
        )
    if label in ("Revista", "Antologia", "Agrupacion"):
        return " ".join(
            p
            for p in [
                n.get("titulo") or n.get("nombre"),
                n.get("descripcion") or n.get("caracteristica_general"),
            ]
            if p
        )
    return n.get("text") or n.get("titulo") or n.get("nombre") or ""


def backfill_label(session, label: str, apply: bool, limit: int) -> dict:
    key = "fichaId" if label != "Chunk" else "chunk_id"
    rows = list(
        session.run(
            f"""
            MATCH (n:{label})
            WHERE n.embedding IS NULL
               OR n.embedding_version IS NULL
               OR n.embedding_version <> $ver
               OR size(n.embedding) <> $dim
            RETURN n
            LIMIT $limit
            """,
            limit=limit,
            ver=Config.EMBEDDING_VERSION,
            dim=Config.EMBEDDING_DIMENSION,
        )
    )
    pending = []
    for r in rows:
        n = dict(r["n"])
        if needs_update(n):
            pending.append(n)

    updated = 0
    if apply and pending:
        meta = embedding_meta()
        batch_size = max(1, Config.EMBEDDING_BATCH_SIZE)
        # Procesar en lotes para no saturar Ollama
        for start in range(0, len(pending), batch_size):
            batch = pending[start : start + batch_size]
            textos = [texto_from_node(label, n) for n in batch]
            vecs = generar_embeddings_batch(textos)
            for n, vec in zip(batch, vecs):
                if not vec:
                    continue
                session.run(
                    f"""
                    MATCH (n:{label} {{{key}: $id}})
                    SET n.embedding = $emb,
                        n.embedding_model = $model,
                        n.embedding_dimension = $dim,
                        n.embedding_version = $ver
                    """,
                    id=n.get(key),
                    emb=vec,
                    model=meta["embedding_model"],
                    dim=meta["embedding_dimension"],
                    ver=meta["embedding_version"],
                )
                updated += 1

    return {"label": label, "scanned": len(rows), "pending": len(pending), "updated": updated}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--labels",
        default="Autor,Obra,Critica,Chunk,Multimedia,MitoLeyenda,Revista,Antologia,Agrupacion",
    )
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args()
    apply = bool(args.apply)

    if not db.test_connection():
        print("Neo4j no disponible")
        return 2

    labels = [x.strip() for x in args.labels.split(",") if x.strip()]
    results = []
    with db.driver.session() as session:
        for label in labels:
            results.append(backfill_label(session, label, apply, args.limit))

    import json
    print(json.dumps({"apply": apply, "version": Config.EMBEDDING_VERSION, "results": results}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
