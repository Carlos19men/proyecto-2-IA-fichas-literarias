"""
Quality gate de chat por entidad principal (8 preguntas reales).

Uso (stack arriba, tras rebuild API):
  python scripts/validar_golden_chat.py --quality-gate
  python scripts/validar_golden_chat.py  # suite PRO-31 legacy
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FIXTURE_PRO31 = ROOT / "tests" / "fixtures" / "golden_chat_questions.json"
FIXTURE_QUALITY = ROOT / "tests" / "fixtures" / "golden_chat_quality_gate.json"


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


def run_pro31(api: str, fixture: Path) -> int:
    cases = json.loads(fixture.read_text(encoding="utf-8"))
    hits = 0
    mentions = 0
    results = []

    for case in cases:
        try:
            resp = chat(api, case["query"])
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
        "suite": "pro31",
        "n": len(cases),
        "hit_at_5_ratio": hits / n,
        "mention_ratio": mentions / n,
        "results": results,
        "pass_hit": (hits / n) >= 0.8,
        "pass_mention": (mentions / n) >= 0.9,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["pass_hit"] else 1


def run_quality_gate(api: str, fixture: Path) -> int:
    from tests.test_chat_assertions import evaluar_caso_quality_gate

    cases = json.loads(fixture.read_text(encoding="utf-8"))
    results = []
    ok_n = 0

    for case in cases:
        try:
            resp = chat(api, case["query"])
        except Exception as e:
            results.append({"id": case["id"], "ok": False, "fallos": [str(e)]})
            continue
        ev = evaluar_caso_quality_gate(case, resp)
        results.append(ev)
        if ev["ok"]:
            ok_n += 1

    n = len(cases) or 1
    summary = {
        "suite": "quality_gate",
        "n": len(cases),
        "ok": ok_n,
        "ratio": ok_n / n,
        "pass": ok_n == n,
        "results": results,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["pass"] else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-url", default=os.getenv("API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--fixture", default=None)
    parser.add_argument(
        "--quality-gate",
        action="store_true",
        help="Ejecuta la batería de 8 preguntas de entidad principal",
    )
    args = parser.parse_args()
    api = args.api_url.rstrip("/")

    if args.quality_gate:
        fixture = Path(args.fixture) if args.fixture else FIXTURE_QUALITY
        return run_quality_gate(api, fixture)

    fixture = Path(args.fixture) if args.fixture else FIXTURE_PRO31
    return run_pro31(api, fixture)


if __name__ == "__main__":
    raise SystemExit(main())
