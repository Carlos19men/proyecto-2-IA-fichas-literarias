# PRO-31 — Cerrar flujo de ingesta (PDF ↔ ficha)

## Problema

Al guardar una ficha que venía con PDF adjunto, el PDF quedaba indexado como `DocumentoPDF` “suelto”: había chunks y a veces `Multimedia`, pero **no** se creaba automáticamente:

```text
(DocumentoPDF)-[:REFERENCIA_A]->(Autor | MitoLeyenda | Revista | …)
```

El buscador GraphRAG ya espera esa arista para asociar evidencia PDF a la entidad literaria.

## Solución

Al persistir la ficha (`insertar_ficha` → `_upsert_multimedia`), si el multimedia trae `doc_id`:

1. Se asegura `(DocumentoPDF)-[:REFERENCIA_A]->(entidad)`
2. Se asegura `(Multimedia)-[:REPRESENTA]->(DocumentoPDF)` y `ASOCIADA_A` hacia la entidad
3. Se actualiza en Mongo `entity_label` / `entity_ficha_id` (best-effort) para re-indexaciones futuras

Archivos clave:

- `src/ingestion/pdf/neo4j_projection.py` — `link_document_to_entity`, `persist_document_entity_link`
- `src/database/insertor.py` — llamada desde `_upsert_multimedia` al guardar

## Recorrido E2E a dejar constancia

1. **Subir** ficha + PDF → `POST /api/preparar-lote`
2. **Indexar** → esperar job/`DocumentoPDF` en estado `completed`
3. **Generar** → `POST /api/generar-ficha-grupo` (`archivo_ids` + `documento_ids`)
4. **Guardar** → `POST /api/guardar-ficha`
5. **Verificar grafo** → Cypher `REFERENCIA_A`
6. **Chat** → `POST /api/chat` preguntando por el autor; la respuesta debe mencionarlo

Automatizado:

```bash
python scripts/validar_pro31_e2e.py
# opcional: --skip-chat
```

Continuación: optimización de vectores, RRF, transacciones e IDs canónicos en [`PRO32_OPTIMIZAR_INGESTA_GRAPHRAG.md`](PRO32_OPTIMIZAR_INGESTA_GRAPHRAG.md).

La evidencia JSON se escribe en `docs/evidencia/pro31-e2e-YYYYMMDD-HHMMSS.json`.

### Constancia de corrida (2026-07-16)

Ejecutado contra el stack local (`docker compose` + API reconstruida):

| Paso | Resultado |
|---|---|
| Subir ficha `.md` + PDF | `doc_id=PDF_24d0a5319d45…` |
| Indexar PDF | `estado=completed` |
| Generar grupo | autor `Pro31 Validacion Guayana`, multimedia con `doc_id` |
| Guardar | `fichaId=AUTOR_PRO31VALIDACION_GUAY_7F8CA617` |
| Neo4j `REFERENCIA_A` | `refs=1`, `entity_label=Autor` |
| Chat | menciona al autor; 7 fuentes |

Prueba unitaria (sin Docker):

```bash
python scripts/test_link_pdf_al_guardar.py
```
## Cypher de inspección manual

```cypher
MATCH (d:DocumentoPDF {doc_id: $doc_id})-[:REFERENCIA_A]->(e)
OPTIONAL MATCH (m:Multimedia)-[:REPRESENTA]->(d)
OPTIONAL MATCH (m)-[:ASOCIADA_A]->(e)
RETURN d.doc_id, d.entity_label, d.entity_ficha_id, labels(e) AS entidad, e.fichaId, m.fichaId
```
