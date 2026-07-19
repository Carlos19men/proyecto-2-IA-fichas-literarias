"""
Evalúa un conjunto dorado pequeño contra /api/chat (hit@5 / mención).

Uso (stack arriba):
  python scripts/validar_golden_chat.py
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "golden_chat_questions.json"


def chat(api: str, query: str) -> dict:
    data = json.dumps({"query": query, "history": []}).encode("utf-8")
    req = urllib.request.Request(
        f"{api}/api/chat",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-url", default=os.getenv("API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--fixture", default=str(FIXTURE))
    args = parser.parse_args()

    cases = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
    hits = 0
    mentions = 0
    results = []

    for case in cases:
        try:
            resp = chat(args.api_url.rstrip("/"), case["query"])
        except Exception as e:
            results.append({"id": case["id"], "ok": False, "error": str(e)})
            continue

        fuentes = resp.get("fuentes") or []
        types = {f.get("tipo") for f in fuentes[:5]}
        text = (resp.get("respuesta_texto") or "").lower()
        type_hit = bool(types & set(case.get("expect_types") or []))
        name_hit = any(n.lower() in text for n in case.get("expect_name_contains") or [])
        if type_hit:
            hits += 1
        if name_hit:
            mentions += 1
        results.append({
            "id": case["id"],
            "type_hit": type_hit,
            "name_hit": name_hit,
            "types_top5": list(types),
        })

    n = len(cases) or 1
    summary = {
        "n": len(cases),
        "hit_at_5_ratio": hits / n,
        "mention_ratio": mentions / n,
        "results": results,
        "pass_hit": (hits / n) >= 0.8,
        "pass_mention": (mentions / n) >= 0.9,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["pass_hit"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
