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

## Backfill

```bash
python -m src.ingestion.pdf.cli backfill /ruta/a/pdfs_historicos
python -m src.ingestion.pdf.cli status PDF_<sha256>
```

## Rollback

1. Poner `PDF_INGESTION_V2=false` en `.env` y reiniciar API.
2. El Admin vuelve al flujo legado de `extraer_texto_de_documento` para PDF.
3. Los documentos ya indexados en Mongo/Neo4j **no se borran**; solo deja de encolarse el worker V2.

## Criterios de aceptación

- Mismo PDF dos veces → mismo `doc_id`, `deduplicated=true`.
- Worker reiniciado a mitad → reanuda desde `checkpoint_page`.
- GraphRAG consulta `index_chunks_vector` y `fulltext_chunk_texto`.
- `MAX_CARACTERES_FICHA` solo limita el LLM de fichas, nunca la indexación.
