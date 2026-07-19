# PRO-32 — Optimizar ingesta, vectores y persistencia

Rama: `pro-32-optimizar-ingesta-graphrag` (desde `pro-31-cerrar-flujo-de-ingesta`).

## Objetivos cumplidos

1. Contrato canónico: [`docs/CONTRATO_INGESTA.md`](CONTRATO_INGESTA.md)
2. Diagnóstico dry-run: `python scripts/diagnosticar_grafo_ingesta.py`
3. Constraints por `fichaId` / `doc_id` / `chunk_id`; drop de unicidad global por nombre/titulo
4. Writer único: `insertar_ficha` / `insertar_ficha_tx` (uploader deprecado)
5. Embeddings unificados (`v2-nomic-prefixed`), validación 768d, batch de chunks, Obra persistida
6. Recuperación RRF + intención + top-N enriquecimiento
7. Fuentes en UI de chat (página, fragmento, enlace PDF)
8. Consistencia Mongo↔Neo4j + health profundo `/api/health`
9. Tests unitarios + CI + golden set

## Comandos

```bash
# Esquema
python -m src.database.init_db

# Diagnóstico / backfill
python scripts/diagnosticar_grafo_ingesta.py --dry-run
python scripts/backfill_embeddings.py --dry-run
python scripts/backfill_embeddings.py --apply --limit 100

# Consistencia
python scripts/validar_consistencia_mongo_neo4j.py --doc-id PDF_...
python scripts/validar_consistencia_mongo_neo4j.py --repair

# Tests
pytest tests/test_embeddings_rrf.py tests/test_worker_retries.py tests/test_pdf_ingestion.py -q

# E2E (stack arriba)
python scripts/validar_pro31_e2e.py
python scripts/validar_golden_chat.py
```

## Rollback

1. No aplicar `--apply` de backfill si el diagnóstico falla.
2. Constraints legacy se pueden recrear solo si el dry-run lo exige (no recomendado).
3. Revertir la rama o `git checkout` del commit base PRO-31.
4. `PDF_INGESTION_V2` rollback: ver [`PDF_INGESTION_V2.md`](PDF_INGESTION_V2.md).

## SLOs locales sugeridos

| Métrica | Objetivo |
|---------|----------|
| Dedup 2ª subida PDF | ≤ 5 s |
| Chat warm p95 | ≤ 30 s |
| PDF 1 pág text-layer index | ≤ 60 s |
| Jobs stuck | 0 > 2× lease |

## Health

- `GET /` — liveness
- `GET /api/health` — Neo4j + Mongo + Ollama
