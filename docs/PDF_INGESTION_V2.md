# Rollout PDF_INGESTION_V2

## Activación

1. Asegurar MongoDB + Neo4j + Ollama disponibles (`docker compose up -d`).
2. Copiar `.env.example` → `.env` y dejar `PDF_INGESTION_V2=true`.
3. Inicializar constraints/índices:
   ```bash
   python -m src.database.init_db
   ```
4. Levantar API y worker:
   ```bash
   docker compose up -d api pdf-worker
   # o local:
   # uvicorn src.busqueda.api:app --reload
   # python -m src.ingestion.pdf.worker
   ```
5. Validar health: `GET /` debe incluir `"pdf_ingestion_v2": true`.
6. Health profundo: `GET /api/health` (Neo4j + Mongo + Ollama).

## Backfill

```bash
python -m src.ingestion.pdf.cli backfill /ruta/a/pdfs_historicos
python -m src.ingestion.pdf.cli status PDF_<sha256>
# Embeddings versionados (PRO-32):
python scripts/backfill_embeddings.py --dry-run
python scripts/backfill_embeddings.py --apply --labels Chunk --limit 500
```

## Consistencia Mongo ↔ Neo4j

```bash
python scripts/validar_consistencia_mongo_neo4j.py --doc-id PDF_<sha256>
python scripts/diagnosticar_grafo_ingesta.py --dry-run
```

## Rollback

1. Poner `PDF_INGESTION_V2=false` en `.env` y reiniciar API.
2. El Admin vuelve al flujo legado de `extraer_texto_de_documento` para PDF.
3. Los documentos ya indexados en Mongo/Neo4j **no se borran**; solo deja de encolarse el worker V2.
4. Contrato de grafo PRO-32: ver [`CONTRATO_INGESTA.md`](CONTRATO_INGESTA.md) y [`PRO32_OPTIMIZAR_INGESTA_GRAPHRAG.md`](PRO32_OPTIMIZAR_INGESTA_GRAPHRAG.md).

## Criterios de aceptación

- Mismo PDF dos veces → mismo `doc_id`, `deduplicated=true`.
- Worker reiniciado a mitad → reanuda desde `checkpoint_page`.
- GraphRAG consulta `index_chunks_vector` y `fulltext_chunk_texto` con fusión RRF.
- Jobs fallidos respetan `PDF_JOB_MAX_ATTEMPTS` con backoff.
- Reindexación elimina chunks Neo4j obsoletos del mismo `doc_id`.
- `MAX_CARACTERES_FICHA` solo limita el LLM de fichas, nunca la indexación.
