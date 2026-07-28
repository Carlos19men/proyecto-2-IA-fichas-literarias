# Contrato canónico de ingesta (PRO-32)

## Fuentes de verdad

| Capa | Responsabilidad |
|------|-----------------|
| **MongoDB / GridFS** | PDF original, texto bruto por página, jobs, checkpoints, chunks durables previos a Neo4j; **imágenes JPG/PNG** en `media_originals` |
| **Neo4j** | Proyección GraphRAG: entidades literarias, relaciones, embeddings, chunks indexables |
| **Ollama** | Embeddings (`nomic-embed-text`, 768d) y síntesis de chat |

## Escritor canónico de fichas

- Único camino de persistencia de fichas: `src.database.insertor.insertar_ficha`.
- `src.database.uploader.FichaUploader` está **deprecado** y no debe usarse en API, CLI ni worker.
- API: `POST /api/guardar-ficha` → `poblar_embeddings` → `insertar_ficha`.
- CLI carpeta: `pipeline.procesar_carpeta` → mismo camino.

## Identificadores

| Entidad | Clave canónica | Notas |
|---------|----------------|-------|
| Autor, Obra, Critica, Revista, Antologia, Agrupacion, MitoLeyenda, Multimedia | `fichaId` | Determinista (`generar_id`) |
| DocumentoPDF | `doc_id` = `PDF_<sha256>` | Idempotente por contenido |
| Imagen durable | `media_id` = `IMG_<sha256>` | Idempotente por contenido |
| Chunk PDF | `chunk_id` = `PDF_…_p…_<digest>` | Contenido + página |
| Chunk ficha | `{stem}_chunk_{order}` | Texto de ficha MD/TXT |
| Multimedia PDF | `MEDIA_<doc_id>` | Un nodo por documento |
| Multimedia imagen | `MEDIA_<media_id>` | Un nodo por imagen GridFS |

Los nombres y títulos son propiedades buscables (full-text), **no** claves de unicidad.

## Relaciones canónicas

```
(Autor)-[:ESCRIBIO]->(Obra)
(Autor)-[:COMPILO]->(Antologia|Obra)   # compilador de antologías
(Critica)-[:CRITICA_DE]->(Autor|Obra)
(Autor)-[:PERTENECE_A]->(Agrupacion)
(Autor)-[:PARTICIPO_EN]->(Revista)
(Antologia)-[:CONTIENE_OBRAS_DE]->(Autor)
(Antologia)-[:CONTIENE]->(Obra)
(Autor)-[:RELACIONADO_CON]->(MitoLeyenda)
(Multimedia)-[:ASOCIADA_A]->(Entidad)
(Multimedia)-[:REPRESENTA]->(DocumentoPDF)
(DocumentoPDF)-[:REFERENCIA_A]->(Entidad)
(DocumentoPDF)-[:TIENE_CHUNK]->(Chunk)
(Autor|MitoLeyenda|Revista)-[:TIENE_CHUNK]->(Chunk)   # chunks de ficha
(Obra|Revista|MitoLeyenda|Antologia)-[:TIENE_CHUNK]->(Chunk)  # libros por destino
```

Relaciones legacy (`COLABORO_EN`, etc.) no se crean; el diagnóstico las reporta.

## Embeddings

- Modelo: `OLLAMA_EMBEDDING_MODEL` (default `nomic-embed-text`).
- Dimensión: 768. Versión de texto: `embedding_version` (p. ej. `v2-nomic-prefixed`).
- Prefijos nomic: `search_document:` al indexar, `search_query:` al consultar.
- Multimedia: texto semántico (nombre/tipo/descripción), **nunca** solo URL.

## Diagnóstico

```bash
python scripts/diagnosticar_grafo_ingesta.py --dry-run
python scripts/validar_consistencia_mongo_neo4j.py --doc-id PDF_...
```

## Agrupación jerárquica de multimedia (PRO-33)

Al generar una ficha desde un grupo, cada item de `multimedia` puede llevar `destino`
(`autor` \| `obra` \| `mito` \| `revista` \| `antologia` \| `raiz`) y `titulo_destino`
(obra u entidad nombrada). Sin destino se mantiene el fallback Dice → raíz.

Convención de carpetas, matriz de viabilidad (críticas/agrupaciones fuera de v1) y
follow-ups: [`PRO33_AGRUPACION_JERARQUICA.md`](./PRO33_AGRUPACION_JERARQUICA.md).

## Imágenes durables (JPG/PNG)

### Carga

```
POST /api/multimedia/imagenes  (multipart: archivo)
→ { media_id, nombre, mime_type, width, height, size_bytes, enlace, deduplicated }
```

- Solo `image/jpeg` y `image/png` (validación real con Pillow).
- Bytes en GridFS (`MONGO_GRIDFS_MEDIA_BUCKET`, default `media_originals`).
- Metadato canónico en colección Mongo `media_documents`.
- `enlace` estable: `/api/multimedia/{media_id}/archivo`.

### Descarga

```
GET /api/multimedia/{media_id}/archivo
→ StreamingResponse inline con MIME correcto
```

### Ingesta en ficha

En `POST /api/generar-ficha-grupo`, cada item de `multimedia` puede incluir:

- `media_id` (+ opcional `mime_type`, `width`, `height`, `enlace`)
- o `enlace` = URL `http(s)` **directa** a `.jpg/.jpeg/.png` (sin scrapear páginas)

Neo4j guarda el nodo `Multimedia` con `media_id` / `enlace` y `[:ASOCIADA_A]->` la entidad destino.

### Chat: imágenes debajo de la respuesta

`POST /api/chat` incluye:

```json
"imagenes_relacionadas": [
  {
    "id": "MEDIA_IMG_…",
    "url": "/api/multimedia/IMG_…/archivo",
    "nombre": "portada.jpg",
    "entidad_tipo": "Obra",
    "entidad_id": "OBRA_…",
    "entidad_nombre": "…",
    "width": 800,
    "height": 1200
  }
]
```

Hasta `CHAT_MAX_RELATED_IMAGES` (default 6). Solo imágenes públicas y servibles
(internas GridFS o URL directa). `metadata.imagenes` de la LiteraryCard se mantiene
sin cambios.
