"""
Diagnóstico del grafo de ingesta (PRO-32).

Modo --dry-run (default): solo reporta.
Modo --apply: aplica reparaciones seguras documentadas (hoy: recrear fulltext crítica).

Uso:
  python scripts/diagnosticar_grafo_ingesta.py
  python scripts/diagnosticar_grafo_ingesta.py --json docs/evidencia/diagnostico.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.database.connection import db


def _count(session, cypher: str, **params) -> int:
    rec = session.run(cypher, **params).single()
    return int(rec["n"]) if rec else 0


def diagnosticar(session) -> dict:
    report: dict = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ok": True,
        "issues": [],
        "stats": {},
    }

    labels = [
        "Autor", "Obra", "Critica", "Revista", "Antologia",
        "Agrupacion", "MitoLeyenda", "Multimedia", "DocumentoPDF", "Chunk",
    ]
    for label in labels:
        report["stats"][label] = _count(session, f"MATCH (n:{label}) RETURN count(n) AS n")

    # Autores sin fichaId
    n = _count(session, "MATCH (a:Autor) WHERE a.fichaId IS NULL RETURN count(a) AS n")
    if n:
        report["issues"].append({"severity": "high", "code": "autor_sin_fichaId", "count": n})

    # Homónimos (mismo nombres+apellidos, distintos fichaId)
    rows = session.run(
        """
        MATCH (a:Autor)
        WHERE a.nombres IS NOT NULL AND a.apellidos IS NOT NULL
        WITH a.nombres AS n, a.apellidos AS ap, collect(a.fichaId) AS ids
        WHERE size(ids) > 1
        RETURN n, ap, ids
        LIMIT 50
        """
    )
    homonimos = [dict(r) for r in rows]
    if homonimos:
        report["issues"].append({
            "severity": "high",
            "code": "autores_homonimos",
            "count": len(homonimos),
            "samples": homonimos[:10],
        })

    # Títulos de obra duplicados con distintos fichaId
    obra_dup = list(session.run(
        """
        MATCH (o:Obra)
        WHERE o.titulo IS NOT NULL
        WITH o.titulo AS t, collect(o.fichaId) AS ids
        WHERE size(ids) > 1
        RETURN t AS titulo, ids
        LIMIT 30
        """
    ))
    if obra_dup:
        report["issues"].append({
            "severity": "medium",
            "code": "obras_titulo_duplicado",
            "count": len(obra_dup),
            "samples": [dict(r) for r in obra_dup[:10]],
        })

    # Multimedia duplicada (mismo doc_id, distintos nodos)
    media_dup = list(session.run(
        """
        MATCH (m:Multimedia)
        WHERE m.doc_id IS NOT NULL
        WITH m.doc_id AS d, collect(m.fichaId) AS ids, collect(m.enlace) AS enlaces
        WHERE size(ids) > 1
        RETURN d AS doc_id, ids, enlaces
        LIMIT 30
        """
    ))
    if media_dup:
        report["issues"].append({
            "severity": "high",
            "code": "multimedia_duplicada_por_doc",
            "count": len(media_dup),
            "samples": [dict(r) for r in media_dup[:10]],
        })

    # Chunks huérfanos (sin TIENE_CHUNK entrante)
    orphans = _count(
        session,
        """
        MATCH (c:Chunk)
        WHERE NOT ()-[:TIENE_CHUNK]->(c)
        RETURN count(c) AS n
        """,
    )
    if orphans:
        report["issues"].append({"severity": "medium", "code": "chunks_huerfanos", "count": orphans})

    # Embeddings ausentes o dimensión incorrecta
    for label in ("Autor", "Obra", "Critica", "Chunk", "Multimedia"):
        missing = _count(
            session,
            f"MATCH (n:{label}) WHERE n.embedding IS NULL RETURN count(n) AS n",
        )
        bad_dim = _count(
            session,
            f"""
            MATCH (n:{label})
            WHERE n.embedding IS NOT NULL AND size(n.embedding) <> 768
            RETURN count(n) AS n
            """,
        )
        if missing:
            report["issues"].append({
                "severity": "medium",
                "code": f"{label.lower()}_sin_embedding",
                "count": missing,
            })
        if bad_dim:
            report["issues"].append({
                "severity": "high",
                "code": f"{label.lower()}_dim_incorrecta",
                "count": bad_dim,
            })

    # Relaciones legacy
    legacy = _count(session, "MATCH ()-[r:COLABORO_EN]->() RETURN count(r) AS n")
    if legacy:
        report["issues"].append({
            "severity": "low",
            "code": "relacion_legacy_COLABORO_EN",
            "count": legacy,
            "hint": "Migrar a PARTICIPO_EN",
        })

    # DocumentoPDF sin chunks
    docs_sin = _count(
        session,
        """
        MATCH (d:DocumentoPDF)
        WHERE NOT (d)-[:TIENE_CHUNK]->(:Chunk)
        RETURN count(d) AS n
        """,
    )
    if docs_sin:
        report["issues"].append({
            "severity": "medium",
            "code": "documento_sin_chunks",
            "count": docs_sin,
        })

    # Fulltext crítica: comprobar si indexa autor_critica
    idxs = list(session.run("SHOW FULLTEXT INDEXES YIELD name, labelsOrTypes, properties RETURN *"))
    critica_ft = [dict(r) for r in idxs if r.get("name") == "fulltext_critica_titles"]
    report["stats"]["fulltext_critica"] = critica_ft
    if critica_ft:
        props = critica_ft[0].get("properties") or []
        if "autor" in props and "autor_critica" not in props:
            report["issues"].append({
                "severity": "high",
                "code": "fulltext_critica_propiedad_incorrecta",
                "detail": "Indexa c.autor pero la propiedad persistida es autor_critica",
            })

    high = [i for i in report["issues"] if i.get("severity") == "high"]
    report["ok"] = len(high) == 0
    return report


def aplicar_reparaciones_seguras(session, report: dict) -> list[str]:
    done = []
    codes = {i["code"] for i in report.get("issues", [])}
    if "fulltext_critica_propiedad_incorrecta" in codes:
        session.run("DROP INDEX fulltext_critica_titles IF EXISTS")
        session.run(
            """
            CREATE FULLTEXT INDEX fulltext_critica_titles IF NOT EXISTS
            FOR (c:Critica)
            ON EACH [c.titulo, c.autor_critica, c.descripcion_resumen]
            """
        )
        done.append("recreated_fulltext_critica_titles")
    return done


def main() -> int:
    parser = argparse.ArgumentParser(description="Diagnóstico grafo ingesta PRO-32")
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--apply", action="store_true", help="Aplica reparaciones seguras")
    parser.add_argument("--json", dest="json_path", default="")
    args = parser.parse_args()

    if not db.test_connection():
        print("ERROR: Neo4j no disponible")
        return 2

    with db.driver.session() as session:
        report = diagnosticar(session)
        if args.apply:
            report["repairs"] = aplicar_reparaciones_seguras(session, report)

    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    if args.json_path:
        path = Path(args.json_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"\nEscrito: {path}")

    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
