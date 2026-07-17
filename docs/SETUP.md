# Puesta en marcha del equipo (PRO-31)

Guía corta para levantar Neo4j, MongoDB, API, worker PDF y el frontend Next.js.

## Checklist (primera vez)

- [ ] Docker Desktop / Engine instalado y corriendo
- [ ] Python 3.11+ con venv y `pip install -r requirements.txt`
- [ ] Node.js 20+ y `pnpm` (`corepack enable && corepack prepare pnpm@10.26.0 --activate`)
- [ ] Ollama instalado con modelos:
  ```bash
  ollama pull llama3
  ollama pull nomic-embed-text
  ```
- [ ] Copiar entorno: `cp .env.example .env` y ajustar contraseñas si hace falta
- [ ] Infra: `docker compose --env-file .env up -d`
- [ ] Esquema Neo4j: `python -m src.database.init_db`
- [ ] Frontend: `pnpm install && pnpm dev`
- [ ] Abrir http://localhost:3000 (admin) y http://localhost:7474 (Neo4j Browser)
- [ ] (Opcional) Validar cierre de ingesta: `python scripts/validar_pro31_e2e.py`

## Variables de entorno mínimas

| Variable | Para qué | Valor típico local |
|---|---|---|
| `NEO4J_URI` | Driver Python / scripts | `bolt://localhost:7687` |
| `NEO4J_USERNAME` / `NEO4J_PASSWORD` | Auth Neo4j | `neo4j` / (la de tu `.env`) |
| `MONGO_URI` | PDF V2 + GridFS | ver `.env.example` |
| `OLLAMA_BASE_URL` | LLM y embeddings (scripts en el **host**) | `http://localhost:11434` |

> **Nota Docker:** `api` y `pdf-worker` ignoran el `OLLAMA_BASE_URL` del `.env` y usan
> `http://host.docker.internal:11434` (con `extra_hosts: host-gateway`). Si dejas
> `localhost` en el contenedor, verás `Connection refused` / HTTP 422 al generar fichas.
| `OLLAMA_MODEL` | Chat / extracción | `llama3` |
| `OLLAMA_EMBEDDING_MODEL` | Vectores 768d | `nomic-embed-text` |
| `PDF_INGESTION_V2` | Ingesta durable de PDF | `true` |
| `NEXT_PUBLIC_API_URL` | Front → API | `http://localhost:8000` |

Plantilla completa: [`.env.example`](../.env.example). Detalle PDF: [`PDF_INGESTION_V2.md`](./PDF_INGESTION_V2.md).

## Comandos habituales

```bash
# 1) Bases + API + pdf-worker (recomendado)
docker compose --env-file .env up -d

# 2) Inicializar constraints/índices (solo si el grafo es nuevo)
python -m src.database.init_db

# 3) Frontend (en otra terminal, en el host)
pnpm install
pnpm dev
```

Puertos:

| Servicio | URL / puerto |
|---|---|
| Frontend | http://localhost:3000 |
| API FastAPI | http://localhost:8000 |
| Neo4j Browser | http://localhost:7474 |
| Neo4j Bolt | `bolt://localhost:7687` |
| MongoDB | `localhost:27017` |

Detener infra sin borrar datos:

```bash
docker compose down
```

## Alternativa práctica: ¿cómo correr Neo4j y el front?

### Recomendación del equipo

**Neo4j + Mongo + API + pdf-worker en Docker Compose; frontend con `pnpm dev` en el host.**

Es el equilibrio más práctico: la base de grafos y el worker PDF quedan estables y reproducibles, mientras el front conserva hot-reload rápido y depuración sencilla en el IDE.

### Opciones comparadas

| Enfoque | Cómo | Pros | Contras |
|---|---|---|---|
| **A. Compose para infra+API; front en host** (recomendado) | `docker compose up -d` + `pnpm dev` | Un comando para backends; front ágil; coincide con `NEXT_PUBLIC_API_URL=localhost:8000` | Hay que recordar dos terminales (Compose + pnpm) |
| **B. Solo Neo4j+Mongo en Compose; API/worker/front en host** | Compose parcial + `uvicorn` + `python -m src.ingestion.pdf.worker` + `pnpm dev` | Máximo control al depurar Python | Más procesos manuales; fácil olvidar el worker y dejar PDFs en `indexando` |
| **C. Todo en Docker (incl. front)** | Añadir servicio `web` al compose | Arranque “único” para demos | Rebuild lento; peor DX de Next; mapear Ollama/`host.docker.internal` más frágil |
| **D. Script único `dev.sh`** que levanta Compose y luego `pnpm dev` | Orquestación local | Menos fricción para onboarding | Oculta fallos si un servicio no arranca; hay que diseñar señales de “healthy” |

### ¿Conviene “sincronizar” Neo4j y el front?

**Sincronizar** = arrancar ambos (y dependencias) con un solo flujo y esperar a que Neo4j esté healthy antes de abrir el front/API.

| | Pros | Contras |
|---|---|---|
| **Sincronizado** (Compose `depends_on` + healthcheck; script que espera `:7474`/`:8000` antes de `pnpm dev`) | Menos errores de “Connection refused”; onboarding más corto; orden de arranque correcto | Acopla el ciclo de vida: reiniciar el front no debería reiniciar Neo4j; scripts frágiles en Windows/WSL; enciende más RAM de la necesaria si solo editas UI |
| **Independiente** (Compose aparte, front aparte) | Puedes dejar Neo4j días encendido; reinicias solo lo que cambias; mejor para desarrollo diario del front | Hay que documentar el orden; un compañero nuevo puede abrir el front sin API/Neo4j |

**Conclusión:** sincroniza el **arranque inicial** (healthchecks de Compose + checklist), pero mantén los procesos **independientes en runtime**: Neo4j/Mongo/API como servicios de larga vida; front como proceso de desarrollo aparte.

## Verificación rápida del cierre de ingesta (PRO-31)

Tras guardar una ficha con PDF adjunto debe existir:

```cypher
MATCH (d:DocumentoPDF)-[:REFERENCIA_A]->(a)
RETURN d.doc_id, labels(a), a.fichaId, a.nombres, a.apellidos, a.titulo
LIMIT 25
```

Script automatizado (API + Neo4j + chat):

```bash
python scripts/validar_pro31_e2e.py
```

Detalle del flujo y evidencia: [`PRO31_CERRAR_FLUJO_INGESTA.md`](./PRO31_CERRAR_FLUJO_INGESTA.md).
