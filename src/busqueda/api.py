"""
API REST de LetraScopio — Backend FastAPI.

Expone el endpoint POST /api/chat para que el front-end en Next.js
envíe la pregunta del usuario y reciba la respuesta enriquecida
con datos del grafo literario en Neo4j.
"""

import logging
import sys
import uuid
import time as _time
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ValidationError
from typing import List, Optional

from src.busqueda.buscador import GraphRAGSearcher
from src.config import Config

# El pipeline de ingesta usa emojis en sus prints (ej. poblar_embeddings, insertar_ficha).
# En Windows la consola por defecto usa cp1252 y no puede codificarlos, lo que rompe
# /api/guardar-ficha con un UnicodeEncodeError. Forzamos UTF-8 en stdout/stderr.
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

logger = logging.getLogger(__name__)

# ─── Aplicación FastAPI ───────────────────────────────────────────

app = FastAPI(
    title="LetraScopio API",
    description="API del motor de búsqueda GraphRAG para literatura venezolana",
    version="0.1.0",
)

# Habilitar CORS para permitir peticiones desde el front-end Next.js
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Instancia global del buscador (se inicializa una sola vez al arrancar)
searcher = GraphRAGSearcher()


# ─── Modelos de Request / Response ────────────────────────────────

class ChatMessage(BaseModel):
    role: str
    content: str

class ChatRequest(BaseModel):
    query: str
    history: List[ChatMessage] = []

class ChatMetadata(BaseModel):
    nombre: str
    disciplina: str
    periodo: str
    lugar: str
    imagenes: Optional[List[str]] = None
    audios: Optional[List[str]] = None
    pdfs: Optional[List[str]] = None

class ChatFuente(BaseModel):
    tipo: str
    doc_id: Optional[str] = None
    nombre: Optional[str] = None
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    fragmento: Optional[str] = None
    score: Optional[float] = None
    enlace: Optional[str] = None


class ChatImagenRelacionada(BaseModel):
    id: str
    url: str
    nombre: Optional[str] = None
    entidad_tipo: Optional[str] = None
    entidad_id: Optional[str] = None
    entidad_nombre: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None


class ChatResponse(BaseModel):
    respuesta_texto: str
    metadata: Optional[ChatMetadata] = None
    relatedQuestions: List[str] = []
    fuentes: List[ChatFuente] = []
    imagenes_relacionadas: List[ChatImagenRelacionada] = []


# ─── Endpoints ────────────────────────────────────────────────────

@app.get("/")
def root():
    """Health check — verifica que el servidor está vivo."""
    return {
        "status": "ok",
        "service": "LetraScopio API",
        "version": "0.2.0",
        "pdf_ingestion_v2": Config.PDF_INGESTION_V2,
        "embedding_version": Config.EMBEDDING_VERSION,
    }


@app.get("/api/health")
def health_deep():
    """Health profundo: Neo4j, MongoDB y Ollama (≤3s cada uno)."""
    import time
    import urllib.request
    from src.database.connection import db
    from src.database import mongo as mongo_mod

    checks: dict = {}
    overall = True

    t0 = time.perf_counter()
    neo_ok = db.test_connection()
    checks["neo4j"] = {"ok": neo_ok, "ms": round((time.perf_counter() - t0) * 1000, 1)}
    overall = overall and neo_ok

    t0 = time.perf_counter()
    try:
        mongo_ok = mongo_mod.ping_mongo()
    except Exception as e:
        mongo_ok = False
        checks["mongodb"] = {"ok": False, "error": str(e)}
    else:
        checks["mongodb"] = {"ok": mongo_ok, "ms": round((time.perf_counter() - t0) * 1000, 1)}
    overall = overall and mongo_ok

    t0 = time.perf_counter()
    ollama_ok = False
    try:
        url = f"{Config.OLLAMA_BASE_URL.rstrip('/')}/api/tags"
        with urllib.request.urlopen(url, timeout=3) as resp:
            ollama_ok = resp.status == 200
    except Exception as e:
        checks["ollama"] = {"ok": False, "error": str(e)}
    else:
        checks["ollama"] = {"ok": ollama_ok, "ms": round((time.perf_counter() - t0) * 1000, 1)}
    overall = overall and ollama_ok

    return {
        "status": "ok" if overall else "degraded",
        "checks": checks,
        "pdf_ingestion_v2": Config.PDF_INGESTION_V2,
        "embedding_version": Config.EMBEDDING_VERSION,
    }


@app.get("/api/stats")
def get_stats():
    """
    Devuelve el número total de fichas únicas almacenadas en Neo4j.
    Cuenta los fichaId distintos registrados en el grafo.
    """
    try:
        with db.driver.session() as session:
            result = session.run(
                "MATCH (n) WHERE n.fichaId IS NOT NULL "
                "RETURN count(DISTINCT n.fichaId) AS total"
            )
            total_fichas = result.single()["total"]
        return {"status": "ok", "total_fichas": total_fichas}
    except Exception as e:
        return {"status": "error", "message": str(e), "total_fichas": 0}


@app.get("/api/debug")
def debug_search(q: str = "Ramon Isidro"):
    """
    Endpoint de diagnóstico: ejecuta la búsqueda paso a paso y muestra
    qué encuentra en cada etapa (fulltext, vectorial, enriquecimiento).
    """
    import logging
    from src.database.connection import db

    log = []
    log.append(f"Query recibida: '{q}'")

    # 1. Conexión
    ok = db.test_connection()
    log.append(f"Conexión Neo4j: {'OK' if ok else 'FALLO'}")
    if not ok:
        return {"log": log, "error": "Sin conexión Neo4j"}

    from src.busqueda.buscador import _escapar_lucene, INDICES_FULLTEXT

    q_escaped = _escapar_lucene(q)
    log.append(f"Query escapada: '{q_escaped}'")

    resultados_ft = []
    with db.driver.session() as session:
        # 2. Test fulltext por cada índice
        for index_name, label in INDICES_FULLTEXT:
            try:
                records = session.run(
                    """
                    CALL db.index.fulltext.queryNodes($indexName, $texto)
                    YIELD node, score
                    RETURN node, score
                    LIMIT 3
                    """,
                    indexName=index_name,
                    texto=q_escaped,
                )
                rows = list(records)
                if rows:
                    for r in rows:
                        nodo = dict(r["node"])
                        nodo.pop("embedding", None)
                        resultados_ft.append({
                            "indice": index_name,
                            "label": label,
                            "score": r["score"],
                            "nodo": nodo,
                        })
                    log.append(f"  Índice {index_name} ({label}): {len(rows)} resultado(s)")
                else:
                    log.append(f"  Índice {index_name} ({label}): sin resultados")
            except Exception as e:
                log.append(f"  Índice {index_name} ERROR: {e}")

        # 3. Contar nodos Autor
        try:
            total = session.run("MATCH (a:Autor) RETURN count(a) AS total").single()
            log.append(f"Total nodos Autor en BD: {total['total'] if total else '?'}")
        except Exception as e:
            log.append(f"Error contando autores: {e}")

    return {
        "log": log,
        "resultados_fulltext": resultados_ft,
        "total_encontrados": len(resultados_ft),
    }


# Una ficha real ocupa 1-3 páginas (2-10k caracteres). Textos mucho más largos
# (libros digitalizados, OCR de cientos de páginas) no son fichas y el LLM local
# no puede procesarlos: se rechazan con un mensaje claro.
MAX_CARACTERES_FICHA = 25_000

MENSAJE_TEXTO_MUY_LARGO = (
    "El documento tiene {n} caracteres: es demasiado largo para ser una ficha "
    "(parece un libro u obra completa digitalizada). Este flujo extrae fichas de 1-3 páginas. "
    "Sube el documento de la ficha; el libro puede adjuntarse como multimedia (PDF) del grupo."
)

# ─── LoteStore ────────────────────────────────────────────────────────────────
# Almacén temporal en memoria: texto + chunks de archivos recién subidos.
# Cada entrada expira al cabo de 1 hora; la limpieza es perezosa (al acceder).
# Si el backend se reinicia, las entradas se pierden; el frontend mostrará
# "lote expirado" y pedirá volver a subir los archivos.

_LOTE_TTL = 3600  # segundos
_lote: dict = {}


def _lote_limpiar() -> None:
    ahora = _time.time()
    expirados = [k for k, v in _lote.items() if ahora - v["ts"] > _LOTE_TTL]
    for k in expirados:
        del _lote[k]


def _lote_guardar(
    nombre: str,
    texto: str,
    chunks: list,
    tipo: str,
    clave: Optional[str],
    estado: str,
) -> str:
    _lote_limpiar()
    aid = str(uuid.uuid4())
    _lote[aid] = {
        "nombre": nombre,
        "texto": texto,
        "chunks": chunks,
        "tipo": tipo,
        "clave": clave,
        "estado": estado,
        "ts": _time.time(),
    }
    return aid


def _lote_obtener(aid: str) -> Optional[dict]:
    entry = _lote.get(aid)
    if entry is None:
        return None
    if _time.time() - entry["ts"] > _LOTE_TTL:
        del _lote[aid]
        return None
    return entry


class GenerarFichaRequest(BaseModel):
    texto: str
    modelo: str = "llama3"
    nombre_autor: Optional[str] = None


def extraer_ficha_desde_texto(texto: str, modelo: str = "llama3", nombre_autor: Optional[str] = None) -> dict:
    """
    Extrae la ficha literaria estructurada desde texto plano.

    Usa el pipeline de extracción de la rama Fichas_JSON (parsers determinísticos
    por tipo de ficha + LLM con mapeo semántico completo — ver comparativa PRO-28),
    y aplica `markdown_parser.complementar_desde_markdown` como post-proceso para
    fichas con encabezados Markdown simples (## Identidad, ## Obras, ## Críticas).
    """
    from src.ingestion.extractor import extraer_json_de_ficha
    from src.ingestion.markdown_parser import complementar_desde_markdown

    ficha = extraer_json_de_ficha(texto, modelo=modelo)
    ficha = complementar_desde_markdown(ficha, texto)

    if nombre_autor and ficha.autor is not None and (
        not ficha.autor.nombres or ficha.autor.nombres.lower() in ("desconocido", "")
    ):
        partes = nombre_autor.strip().split(maxsplit=1)
        ficha.autor.nombres = partes[0]
        ficha.autor.apellidos = partes[1] if len(partes) > 1 else ""
        ficha.autor.nombre_completo = nombre_autor.strip()

    return ficha.model_dump(exclude_none=True)


def extraer_texto_de_documento(nombre: str, contenido: bytes) -> str:
    """
    Extrae texto plano de un documento (Word o PDF).

    - .docx: usa mammoth.extract_raw_text (no requiere pandoc).
    - .doc (binario legado): intenta pypandoc; suele requerir LibreOffice/antiword,
      por lo que puede no estar disponible en todos los entornos.
    - .pdf: usa PyMuPDF (fitz). Si el PDF no tiene capa de texto (escaneado o
      basado en imágenes) devuelve un error claro en vez de texto basura.
    """
    import io
    import os

    ext = os.path.splitext(nombre)[1].lower()

    if ext in (".txt", ".md"):
        try:
            return contenido.decode("utf-8", errors="replace").strip()
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"No se pudo leer el archivo de texto: {e}")

    if ext == ".pdf":
        try:
            import fitz  # PyMuPDF
        except ImportError:
            raise HTTPException(status_code=500, detail="Falta la dependencia 'PyMuPDF' para leer PDF.")
        try:
            doc = fitz.open(stream=contenido, filetype="pdf")
            partes = [pagina.get_text() for pagina in doc]
            doc.close()
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"No se pudo leer el PDF: {e}")
        texto = "\n".join(partes).strip()
        if not texto:
            raise HTTPException(
                status_code=422,
                detail="El PDF no contiene texto extraíble: parece escaneado o basado en imágenes. "
                       "Para este tipo de archivo se necesita OCR (pendiente para PRO-22). "
                       "Usa un PDF con texto real, o el .docx original de la ficha.",
            )
        return texto

    if ext == ".docx":
        try:
            import mammoth
        except ImportError:
            raise HTTPException(status_code=500, detail="Falta la dependencia 'mammoth' para leer .docx")
        try:
            resultado = mammoth.extract_raw_text(io.BytesIO(contenido))
            texto = (resultado.value or "").strip()
            if not texto:
                raise HTTPException(status_code=422, detail="El .docx no contiene texto extraíble.")
            return texto
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"No se pudo leer el .docx: {e}")

    if ext == ".doc":
        import tempfile
        try:
            import pypandoc
        except ImportError:
            raise HTTPException(
                status_code=415,
                detail="Los .doc (formato binario antiguo) no se pueden convertir en este entorno. "
                       "Convierte el archivo a .docx e inténtalo de nuevo.",
            )
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".doc", delete=False) as tmp:
                tmp.write(contenido)
                tmp_path = tmp.name
            texto = pypandoc.convert_file(tmp_path, "plain").strip()
            if not texto:
                raise HTTPException(status_code=422, detail="El .doc no contiene texto extraíble.")
            return texto
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=415,
                detail="No se pudo convertir el .doc (formato binario antiguo). "
                       "Convierte el archivo a .docx e inténtalo de nuevo.",
            )
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)

    raise HTTPException(status_code=415, detail=f"Formato de documento no soportado: {ext}")


@app.post("/api/extraer-texto-doc")
async def extraer_texto_doc(archivo: UploadFile = File(...)):
    """
    Recibe un documento (.docx/.doc/.pdf) y devuelve su texto plano.
    El frontend usa este endpoint para convertir el archivo antes de generar la ficha.
    """
    nombre = archivo.filename or "documento.docx"
    if Config.PDF_INGESTION_V2 and nombre.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=410,
            detail=(
                "La extracción síncrona de PDF está deshabilitada con PDF_INGESTION_V2. "
                "Usa POST /api/documentos/pdf o /api/preparar-lote."
            ),
        )
    contenido = await archivo.read()
    texto = extraer_texto_de_documento(nombre, contenido)
    return {"texto": texto, "nombre": archivo.filename}


# ─── Ingesta PDF V2 (asíncrona / durable) ─────────────────────────

@app.post("/api/documentos/pdf", status_code=202)
async def upload_documento_pdf(archivo: UploadFile = File(...)):
    """Sube un PDF a GridFS y encola un job de ingesta durable."""
    from src.ingestion.pdf.service import PdfIngestionService

    if not Config.PDF_INGESTION_V2:
        raise HTTPException(status_code=503, detail="PDF_INGESTION_V2 está desactivado.")

    nombre = archivo.filename or "documento.pdf"
    contenido = await archivo.read()
    try:
        svc = PdfIngestionService()
        resp = svc.ingest_bytes(filename=nombre, content=contenido)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        logger.exception("Error al ingerir PDF")
        raise HTTPException(status_code=500, detail=f"No se pudo ingerir el PDF: {exc}")
    return resp.model_dump()


@app.get("/api/ingestas/{job_id}")
def get_ingesta_status(job_id: str):
    from src.ingestion.pdf.service import PdfIngestionService

    try:
        return PdfIngestionService().get_job_status(job_id).model_dump()
    except KeyError:
        raise HTTPException(status_code=404, detail="Job no encontrado")


@app.post("/api/ingestas/{job_id}/reintentar", status_code=202)
def reintentar_ingesta(job_id: str):
    from src.ingestion.pdf.service import PdfIngestionService

    try:
        return PdfIngestionService().retry_job(job_id).model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/documentos/{doc_id}")
def get_documento(doc_id: str):
    from src.ingestion.pdf.service import PdfIngestionService

    try:
        return PdfIngestionService().get_document_status(doc_id).model_dump()
    except KeyError:
        raise HTTPException(status_code=404, detail="Documento no encontrado")


@app.get("/api/documentos/{doc_id}/archivo")
def descargar_documento_archivo(doc_id: str):
    from src.ingestion.pdf.service import PdfIngestionService

    svc = PdfIngestionService()
    try:
        doc = svc.get_document_status(doc_id)
        stream = svc.repo.open_pdf_stream(doc_id)
    except (KeyError, FileNotFoundError):
        raise HTTPException(status_code=404, detail="Archivo no encontrado")
    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{doc.nombre}"'},
    )


@app.post("/api/multimedia/imagenes", status_code=201)
async def upload_imagen(archivo: UploadFile = File(...)):
    """Sube una imagen JPG/PNG a GridFS y devuelve media_id + enlace servible."""
    from src.ingestion.media.service import MediaIngestionService, MediaValidationError

    nombre = archivo.filename or "imagen.jpg"
    contenido = await archivo.read()
    try:
        resp = MediaIngestionService().ingest_bytes(filename=nombre, content=contenido)
    except MediaValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        logger.exception("Error al ingerir imagen")
        raise HTTPException(status_code=500, detail=f"No se pudo ingerir la imagen: {exc}")
    return resp.model_dump()


@app.get("/api/multimedia/{media_id}/archivo")
def descargar_multimedia_archivo(media_id: str):
    """Sirve una imagen durable inline con MIME correcto."""
    from src.ingestion.media.service import MediaIngestionService

    svc = MediaIngestionService()
    try:
        stream, doc = svc.open_stream(media_id)
    except (KeyError, FileNotFoundError):
        raise HTTPException(status_code=404, detail="Imagen no encontrada")
    return StreamingResponse(
        stream,
        media_type=doc.mime or "application/octet-stream",
        headers={
            "Content-Disposition": f'inline; filename="{doc.nombre_original}"',
            "Cache-Control": "public, max-age=86400",
        },
    )


@app.get("/api/documentos/{doc_id}/texto")
def descargar_documento_texto(doc_id: str):
    from src.ingestion.pdf.service import PdfIngestionService

    svc = PdfIngestionService()
    try:
        stream = svc.repo.open_raw_text_stream(doc_id)
        doc = svc.get_document_status(doc_id)
    except (KeyError, FileNotFoundError):
        raise HTTPException(status_code=404, detail="Texto bruto no disponible")
    return StreamingResponse(
        stream,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{doc.nombre}.txt"'},
    )


@app.post("/api/preparar-lote")
async def preparar_lote(archivos: List[UploadFile] = File(...)):
    """
    Recibe N archivos en una sola petición multipart, extrae su texto, los chunkea
    y detecta su tipo de ficha usando los parsers determinísticos (sin LLM).

    Con PDF_INGESTION_V2=true los PDF se delegan al servicio durable (Mongo/GridFS)
    y la respuesta incluye doc_id/job_id/progreso asíncrono sin exponer texto.

    El texto y los chunks de otros formatos se almacenan en el LoteStore (memoria,
    TTL 1 h) y la respuesta devuelve SOLO metadatos.

    Estados posibles por archivo:
    - listo: texto extraído dentro del límite, chunks generados, tipo detectado.
    - demasiado_largo: >MAX_CARACTERES_FICHA chars; se sugiere usar como multimedia.
    - indexando: PDF encolado/procesándose en el worker V2.
    - indexado: PDF V2 completado (chunks en Neo4j).
    - escaneado: (legado) PDF sin capa de texto.
    - error: fallo de extracción no recuperable.
    """
    from src.ingestion.chunking import chunk_text
    from src.ingestion.autor_parser import es_ficha_autor, parsear_ficha_autor_desde_texto
    from src.ingestion.mito_parser import es_ficha_mitos, parsear_ficha_mitos_desde_texto
    from src.ingestion.revista_parser import es_ficha_revista, parsear_ficha_revista_desde_texto
    from src.ingestion.pdf.service import PdfIngestionService

    resultados = []
    for arch in archivos:
        nombre = arch.filename or "documento"
        contenido = await arch.read()
        ext = (nombre.rsplit(".", 1)[-1] if "." in nombre else "").lower()

        # ── PDF V2: no usa LoteStore ni truncado ──
        if Config.PDF_INGESTION_V2 and ext == "pdf":
            try:
                svc = PdfIngestionService()
                upload = svc.ingest_bytes(filename=nombre, content=contenido)
                job = svc.get_job_status(upload.job_id)
                estado = "indexado" if job.status == "completed" else "indexando"
                sugerencia = (
                    "PDF encolado para ingesta durable (OCR selectivo + indexación). "
                    "Puedes seguir el progreso con el job_id; no se enviará el libro "
                    "completo al LLM de fichas."
                )
                if job.status == "completed":
                    sugerencia = (
                        f"PDF indexado ({job.total_paginas or '?'} páginas, "
                        f"{job.n_chunks} chunks). Disponible para búsqueda; "
                        "solo aportará texto a la ficha si cabe en el límite del LLM."
                    )
                resultados.append({
                    "archivo_id": None,
                    "doc_id": upload.doc_id,
                    "job_id": upload.job_id,
                    "nombre": nombre,
                    "tipo_detectado": "desconocido",
                    "clave_entidad": None,
                    "n_caracteres": 0,
                    "n_chunks": job.n_chunks,
                    "total_paginas": job.total_paginas,
                    "pages_ocr": job.pages_ocr,
                    "progress_pct": job.progress_pct,
                    "estado": estado,
                    "sugerencia": sugerencia,
                    "deduplicated": upload.deduplicated,
                })
            except Exception as exc:
                resultados.append({
                    "archivo_id": None,
                    "doc_id": None,
                    "job_id": None,
                    "nombre": nombre,
                    "tipo_detectado": "desconocido",
                    "clave_entidad": None,
                    "n_caracteres": 0,
                    "n_chunks": 0,
                    "estado": "error",
                    "sugerencia": f"Error al encolar PDF: {exc}",
                })
            continue

        texto = ""
        estado = "listo"
        sugerencia: Optional[str] = None
        tipo = "desconocido"
        clave: Optional[str] = None
        n_chars = 0

        try:
            texto = extraer_texto_de_documento(nombre, contenido)
            n_chars = len(texto)
        except HTTPException as exc:
            detalle = exc.detail or ""
            if exc.status_code == 422 and "escaneado" in detalle.lower():
                estado = "escaneado"
                sugerencia = (
                    "Este PDF no tiene capa de texto (parece escaneado o basado en imágenes). "
                    "Se adjuntará como multimedia si lo incluyes en un grupo."
                )
            else:
                estado = "error"
                sugerencia = detalle
            resultados.append({
                "archivo_id": None,
                "nombre": nombre,
                "tipo_detectado": tipo,
                "clave_entidad": clave,
                "n_caracteres": 0,
                "n_chunks": 0,
                "estado": estado,
                "sugerencia": sugerencia,
            })
            continue

        if n_chars > MAX_CARACTERES_FICHA:
            estado = "demasiado_largo"
            sugerencia = (
                f"El documento tiene {n_chars:,} caracteres "
                f"(límite por ficha: {MAX_CARACTERES_FICHA:,}). "
                "No se usará completo para generar la ficha con IA, pero sí se "
                "adjuntará como PDF y su texto completo se indexará para búsqueda."
            )

        # Detectar tipo con los parsers determinísticos (sin LLM, instantáneo)
        if es_ficha_mitos(texto):
            tipo = "mito"
            datos = parsear_ficha_mitos_desde_texto(texto)
            mitos = (datos or {}).get("mitos_leyendas") or []
            clave = mitos[0].get("titulo") if mitos else None
        elif es_ficha_revista(texto):
            tipo = "revista"
            datos = parsear_ficha_revista_desde_texto(texto)
            revistas = (datos or {}).get("revistas") or []
            clave = revistas[0].get("titulo") if revistas else None
        elif es_ficha_autor(texto):
            tipo = "autor"
            datos = parsear_ficha_autor_desde_texto(texto)
            if datos:
                a = datos.get("autor") or {}
                n = f"{a.get('nombres', '')} {a.get('apellidos', '')}".strip()
                clave = n or None

        # Si hay texto extraíble, siempre se chunkea para indexación y búsqueda.
        # El estado `demasiado_largo` solo impide mandar el documento completo al
        # LLM para generar ficha, no perder su texto para embeddings.
        chunks: list = []
        if estado != "escaneado":
            chunks = chunk_text(texto, nombre)

        archivo_id = _lote_guardar(nombre, texto, chunks, tipo, clave, estado)

        resultados.append({
            "archivo_id": archivo_id,
            "nombre": nombre,
            "tipo_detectado": tipo,
            "clave_entidad": clave,
            "n_caracteres": n_chars,
            "n_chunks": len(chunks),
            "estado": estado,
            "sugerencia": sugerencia,
        })

    return {"archivos": resultados}


@app.post("/api/generar-ficha")
def generar_ficha(request: GenerarFichaRequest):
    """
    Recibe texto plano extraído de un archivo y devuelve
    la ficha literaria estructurada (JSON) generada por Ollama.
    Soporta selección de modelo (llama3, llama3:8b, etc) y un nombre de
    autor opcional para fichas donde el LLM no logre identificarlo.
    """
    if len(request.texto) > MAX_CARACTERES_FICHA:
        raise HTTPException(
            status_code=422,
            detail=MENSAJE_TEXTO_MUY_LARGO.format(n=len(request.texto)),
        )
    return extraer_ficha_desde_texto(request.texto, request.modelo, request.nombre_autor)


class ArchivoGrupoRequest(BaseModel):
    nombre: str
    texto: str


class MultimediaGrupoRequest(BaseModel):
    nombre: str
    tipo: Optional[str] = None
    doc_id: Optional[str] = None
    media_id: Optional[str] = None
    mime_type: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    enlace: Optional[str] = None
    # Destino jerárquico (PRO-33): autor|obra|mito|revista|antologia|raiz
    destino: Optional[str] = None
    titulo_destino: Optional[str] = None


class GenerarFichaGrupoRequest(BaseModel):
    # Nuevo formato: IDs de archivos en el LoteStore (texto queda en backend)
    archivo_ids: List[str] = []
    # Documentos PDF V2 (Mongo/GridFS) — no usan LoteStore
    documento_ids: List[str] = []
    # Formato heredado: texto completo (se mantiene para compatibilidad)
    archivos: List[ArchivoGrupoRequest] = []
    multimedia: List[MultimediaGrupoRequest] = []
    modelo: str = "llama3"
    nombre_autor: Optional[str] = None


@app.post("/api/generar-ficha-grupo")
def generar_ficha_grupo(request: GenerarFichaGrupoRequest):
    """
    Recibe varios archivos (por IDs del LoteStore, documento_ids PDF V2 o texto
    directo) agrupados como una sola entidad y devuelve UNA sola ficha fusionada.

    - Con archivo_ids: recupera texto y chunks pre-calculados del LoteStore.
      Los archivos marcados demasiado_largo/escaneado se adjuntan como multimedia.
      Aplica validate_ficha_evidence para descartar obras/críticas sin evidencia.
    - Con documento_ids (PDF V2): exige jobs completed; PDFs cortos pueden aportar
      texto al LLM si caben en MAX_CARACTERES_FICHA; los largos solo multimedia+chunks.
    - Con archivos (formato heredado): comportamiento anterior, sin chunks pre-calculados.

    La respuesta incluye `conflictos`: campos donde dos archivos del grupo
    aportaron valores distintos (nunca se descartan en silencio).
    """
    from src.ingestion.extractor import extraer_json_de_ficha
    from src.ingestion.markdown_parser import complementar_desde_markdown
    from src.ingestion.merger import adjuntar_multimedia, fusionar_fichas, tipo_multimedia_por_extension
    from src.ingestion.validator import validate_ficha_evidence
    from src.ingestion.schemas import ChunkSchema
    from src.ingestion.pdf.service import PdfIngestionService
    from src.ingestion.pdf.models import DocumentState

    usa_ids = bool(request.archivo_ids)
    usa_docs = bool(request.documento_ids)
    usa_texto = bool(request.archivos)

    if not usa_ids and not usa_texto and not usa_docs:
        raise HTTPException(status_code=422, detail="El grupo no contiene archivos.")

    fichas_con_origen = []
    archivos_fallidos: list[dict[str, str]] = []
    multimedia_auto: list[dict[str, str]] = []  # de archivos demasiado_largo/escaneado/PDF V2
    todos_chunks: list = []

    if usa_docs:
        svc = PdfIngestionService()
        for doc_id in request.documento_ids:
            try:
                doc = svc.get_document_status(doc_id)
            except KeyError:
                archivos_fallidos.append({
                    "archivo": doc_id,
                    "error": "Documento PDF no encontrado.",
                })
                continue

            if doc.status != DocumentState.COMPLETED.value:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"El documento '{doc.nombre}' ({doc_id}) aún no está indexado "
                        f"(estado={doc.status}). Espera a que el worker termine o reintenta el job."
                    ),
                )

            multimedia_auto.append({
                "nombre": doc.nombre,
                "tipo": "pdf",
                "doc_id": doc_id,
            })

            # Chunks ya indexados en Mongo (manifiesto); se adjuntan a la ficha
            # para evidencia/validación sin reenviar el libro al LLM.
            for ch in svc.repo.list_chunks(doc_id):
                todos_chunks.append({
                    "chunk_id": ch.chunk_id,
                    "source_file": doc.nombre,
                    "order": ch.order,
                    "texto": ch.texto,
                    "metadata": ch.metadata,
                    "embedding": ch.embedding,
                    "doc_id": doc_id,
                    "page_start": ch.page_start,
                    "page_end": ch.page_end,
                })

            texto_ficha = svc.text_for_ficha(doc_id, MAX_CARACTERES_FICHA)
            if texto_ficha and len(texto_ficha.strip()) >= 20:
                try:
                    ficha = extraer_json_de_ficha(texto_ficha, modelo=request.modelo)
                    ficha = complementar_desde_markdown(ficha, texto_ficha)
                    fichas_con_origen.append((doc.nombre, ficha))
                except Exception as e:
                    archivos_fallidos.append({"archivo": doc.nombre, "error": str(e)})

    if usa_ids:
        for aid in request.archivo_ids:
            entry = _lote_obtener(aid)
            if entry is None:
                archivos_fallidos.append({
                    "archivo": aid,
                    "error": (
                        "Lote expirado o ID no encontrado. "
                        "Vuelve a subir los archivos e intenta de nuevo."
                    ),
                })
                continue

            nombre = entry["nombre"]
            estado = entry["estado"]

            # PDFs escaneados: solo multimedia (sin texto indexable).
            if estado == "escaneado":
                multimedia_auto.append({
                    "nombre": nombre,
                    "tipo": tipo_multimedia_por_extension(nombre),
                })
                continue

            texto = entry["texto"]
            chunks = entry["chunks"]

            if len(texto.strip()) < 20:
                archivos_fallidos.append({
                    "archivo": nombre,
                    "error": "El archivo no tiene texto suficiente para extraer una ficha.",
                })
                continue

            # Documentos demasiado largos: no se usan completos para extraer la ficha
            # con LLM, pero sí aportan chunks para búsqueda y se adjuntan como PDF.
            if estado == "demasiado_largo":
                multimedia_auto.append({
                    "nombre": nombre,
                    "tipo": tipo_multimedia_por_extension(nombre),
                })
                todos_chunks.extend(chunks)
                continue

            try:
                ficha = extraer_json_de_ficha(texto, modelo=request.modelo)
                ficha = complementar_desde_markdown(ficha, texto)
                fichas_con_origen.append((nombre, ficha))
                todos_chunks.extend(chunks)
            except Exception as e:
                archivos_fallidos.append({"archivo": nombre, "error": str(e)})

    elif usa_texto:
        # Formato heredado: texto completo en el request
        for archivo in request.archivos:
            if len((archivo.texto or "").strip()) < 20:
                archivos_fallidos.append({
                    "archivo": archivo.nombre,
                    "error": (
                        "El archivo no tiene texto suficiente para extraer una ficha "
                        "(puede ser un PDF escaneado o un documento vacío)."
                    ),
                })
                continue
            if len(archivo.texto) > MAX_CARACTERES_FICHA:
                archivos_fallidos.append({
                    "archivo": archivo.nombre,
                    "error": MENSAJE_TEXTO_MUY_LARGO.format(n=len(archivo.texto)),
                })
                continue
            try:
                ficha = extraer_json_de_ficha(archivo.texto, modelo=request.modelo)
                ficha = complementar_desde_markdown(ficha, archivo.texto)
                fichas_con_origen.append((archivo.nombre, ficha))
            except Exception as e:
                archivos_fallidos.append({"archivo": archivo.nombre, "error": str(e)})

    # Solo documentos PDF V2 sin ficha textual: no se inventa una ficha vacía.
    # Hace falta al menos un .docx/.txt/.md (o un PDF corto que quepa en el LLM).
    if not fichas_con_origen:
        if usa_docs and not usa_ids and not usa_texto:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Los PDF del grupo están indexados como multimedia/chunks, pero ninguno "
                    "aporta texto corto suficiente para generar una ficha. Incluye el .docx "
                    "de la ficha en el mismo grupo."
                ),
            )
        raise HTTPException(
            status_code=422,
            detail=f"Ningún archivo del grupo pudo procesarse. Errores: {archivos_fallidos}",
        )

    resultado = fusionar_fichas(fichas_con_origen)
    resultado.archivos_fallidos = archivos_fallidos

    # Asignar chunks pre-calculados del lote / PDF V2
    if todos_chunks:
        resultado.ficha.chunks = [
            ChunkSchema(**c) if isinstance(c, dict) else c
            for c in todos_chunks
        ]

    # Validar evidencia en los chunks (descarta obras/críticas sin respaldo textual)
    if resultado.ficha.chunks:
        resultado.ficha, _ = validate_ficha_evidence(resultado.ficha)

    # Nombre de autor de fallback
    if request.nombre_autor and resultado.ficha.autor is not None and (
        not resultado.ficha.autor.nombres
        or resultado.ficha.autor.nombres.lower() in ("desconocido", "")
    ):
        partes = request.nombre_autor.strip().split(maxsplit=1)
        resultado.ficha.autor.nombres = partes[0]
        resultado.ficha.autor.apellidos = partes[1] if len(partes) > 1 else ""
        resultado.ficha.autor.nombre_completo = request.nombre_autor.strip()

    # Multimedia: del request (con destino explícito) + auto de PDF/lote sin duplicar doc_id
    docs_con_destino = {m.doc_id for m in request.multimedia if m.doc_id}
    todos_multimedia = list(request.multimedia) + [
        MultimediaGrupoRequest(
            nombre=m["nombre"],
            tipo=m.get("tipo"),
            doc_id=m.get("doc_id"),
            destino=m.get("destino"),
            titulo_destino=m.get("titulo_destino"),
        )
        for m in multimedia_auto
        if not m.get("doc_id") or m.get("doc_id") not in docs_con_destino
    ]
    items: list[dict] = []
    for m in todos_multimedia:
        item = {
            "nombre": m.nombre,
            "tipo": m.tipo or tipo_multimedia_por_extension(m.nombre),
        }
        if m.doc_id:
            item["enlace"] = f"/api/documentos/{m.doc_id}/archivo"
            item["doc_id"] = m.doc_id
        if m.media_id:
            from src.ingestion.media.utils import media_enlace

            item["media_id"] = m.media_id
            item["enlace"] = m.enlace or media_enlace(m.media_id)
            if m.mime_type:
                item["mime_type"] = m.mime_type
            if m.width is not None:
                item["width"] = m.width
            if m.height is not None:
                item["height"] = m.height
        elif m.enlace:
            from src.ingestion.media.utils import es_url_imagen_directa

            # Solo aceptar URLs externas si son enlaces directos a imagen
            if es_url_imagen_directa(m.enlace) or m.enlace.startswith("/api/"):
                item["enlace"] = m.enlace
        if m.destino:
            item["destino"] = m.destino
        if m.titulo_destino:
            item["titulo_destino"] = m.titulo_destino
        items.append(item)
    if items:
        resultado.ficha = adjuntar_multimedia(resultado.ficha, items)

    # Libros enteros: anotar destino en chunks para colgarlos de Obra/Revista/Mito
    # (no se vuelcan a texto_completo). Demasiado_largo / PDF V2 ya aportaron chunks.
    if resultado.ficha.chunks:
        from src.ingestion.chunk_destino import anotar_chunks_con_destino

        anotar_chunks_con_destino(
            resultado.ficha.chunks,
            multimedia_items=items,
            ficha=resultado.ficha,
        )

    return resultado.to_dict()


class DetectarEntidadRequest(BaseModel):
    texto: str
    modelo: str = "llama3"


class DetectarEntidadResponse(BaseModel):
    tipo: str  # "autor" | "mito" | "revista" | "desconocido"
    clave: Optional[str] = None


@app.post("/api/detectar-entidad", response_model=DetectarEntidadResponse)
def detectar_entidad(request: DetectarEntidadRequest):
    """
    Detección rápida de a qué entidad pertenece un texto (autor/mito/revista),
    SIN generar la ficha completa. El frontend usa esto para proponer grupos de
    archivos sueltos que probablemente sean la misma ficha (ej. dos archivos
    del mismo autor), antes de pedirle confirmación al usuario.

    Primero usa los parsers determinísticos (regex, sin LLM, instantáneo).
    Solo si no reconocen la plantilla, hace una llamada corta al LLM limitada
    a los primeros ~2000 caracteres pidiendo únicamente el nombre/título.
    """
    from src.ingestion.autor_parser import es_ficha_autor, parsear_ficha_autor_desde_texto
    from src.ingestion.mito_parser import es_ficha_mitos, parsear_ficha_mitos_desde_texto
    from src.ingestion.revista_parser import es_ficha_revista, parsear_ficha_revista_desde_texto

    texto = request.texto

    if es_ficha_mitos(texto):
        datos = parsear_ficha_mitos_desde_texto(texto)
        mitos = (datos or {}).get("mitos_leyendas") or []
        titulo = mitos[0].get("titulo") if mitos else None
        return DetectarEntidadResponse(tipo="mito", clave=titulo)

    if es_ficha_revista(texto):
        datos = parsear_ficha_revista_desde_texto(texto)
        revistas = (datos or {}).get("revistas") or []
        titulo = revistas[0].get("titulo") if revistas else None
        return DetectarEntidadResponse(tipo="revista", clave=titulo)

    if es_ficha_autor(texto):
        datos = parsear_ficha_autor_desde_texto(texto)
        if datos:
            autor = datos.get("autor") or {}
            nombre = f"{autor.get('nombres', '')} {autor.get('apellidos', '')}".strip()
            return DetectarEntidadResponse(tipo="autor", clave=nombre or None)

    # Fallback liviano: solo el fragmento inicial, y solo se pide el nombre/título.
    fragmento = texto[:2000]
    try:
        from langchain_core.prompts import ChatPromptTemplate
        from langchain_ollama import ChatOllama

        from src.config import Config

        llm = ChatOllama(base_url=Config.OLLAMA_BASE_URL, model=request.modelo, temperature=0)
        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "Identifica SOLO el nombre completo del autor o, si no hay autor, el título "
                    "principal (obra, mito o revista) del siguiente fragmento. "
                    "Responde EXCLUSIVAMENTE con ese nombre o título, sin explicaciones adicionales. "
                    "Si no puedes identificarlo con certeza, responde exactamente: desconocido.",
                ),
                ("human", "{texto}"),
            ]
        )
        respuesta = (prompt | llm).invoke({"texto": fragmento})
        clave = (respuesta.content if hasattr(respuesta, "content") else str(respuesta)).strip()
        clave = clave.strip(" .\"'\n\t")
        if not clave or clave.lower() == "desconocido":
            return DetectarEntidadResponse(tipo="desconocido", clave=None)
        return DetectarEntidadResponse(tipo="autor", clave=clave)
    except Exception:
        return DetectarEntidadResponse(tipo="desconocido", clave=None)


class GuardarFichaRequest(BaseModel):
    ficha: dict


@app.post("/api/guardar-ficha")
def guardar_ficha(request: GuardarFichaRequest):
    """
    Recibe el JSON de una ficha (tal como lo devuelve /api/generar-ficha),
    genera sus embeddings y la persiste en Neo4j usando el pipeline de inserción
    de la rama Fichas_JSON.
    """
    from src.ingestion.schemas import FichaLiterariaSchema
    from src.ingestion.embeddings import poblar_embeddings
    from src.database.insertor import insertar_ficha_tx
    from src.database.connection import db

    try:
        ficha_obj = FichaLiterariaSchema(**request.ficha)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=f"JSON de ficha inválido: {e}")

    if not db.test_connection():
        raise HTTPException(
            status_code=503,
            detail="No hay conexión con Neo4j. Verifica que Docker esté corriendo.",
        )

    ficha_obj = poblar_embeddings(ficha_obj)
    ficha_id = insertar_ficha_tx(ficha_obj)

    return {
        "status": "ok",
        "fichaId": ficha_id,
        "autor": (f"{ficha_obj.autor.nombres} {ficha_obj.autor.apellidos}".strip() if ficha_obj.autor is not None else None),
    }


@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    """
    Endpoint principal del chat. Recibe la consulta del usuario
    y opcionalmente el historial de mensajes previos.
    Las preguntas relacionadas se devuelven vacías aquí —
    el cliente las obtiene luego desde /api/related-questions.
    """
    history_dicts = [{"role": m.role, "content": m.content} for m in request.history]

    resultado = searcher.buscar(
        query=request.query,
        history=history_dicts,
    )

    return ChatResponse(
        respuesta_texto=resultado["respuesta_texto"],
        metadata=ChatMetadata(**resultado["metadata"]) if resultado.get("metadata") else None,
        relatedQuestions=[],  # El cliente las pide por separado
        fuentes=[ChatFuente(**f) for f in resultado.get("fuentes", []) if isinstance(f, dict)],
        imagenes_relacionadas=[
            ChatImagenRelacionada(**img)
            for img in resultado.get("imagenes_relacionadas", [])
            if isinstance(img, dict)
        ],
    )


class RelatedQuestionsRequest(BaseModel):
    query: str
    answer: str


class RelatedQuestionsResponse(BaseModel):
    questions: List[str]


@app.post("/api/related-questions", response_model=RelatedQuestionsResponse)
def related_questions(request: RelatedQuestionsRequest):
    """
    Genera 3 preguntas de seguimiento inteligentes usando el LLM,
    basadas en la consulta del usuario y la respuesta del asistente.
    Se llama justo después de /api/chat para mostrar los chips en tiempo real.
    Si el LLM no está disponible, devuelve preguntas estáticas de fallback.
    """
    preguntas = searcher.generar_preguntas_con_llm(
        query=request.query,
        answer=request.answer,
    )

    # Fallback estático si el LLM no responde
    if not preguntas:
        from src.busqueda.buscador import GraphRAGSearcher
        preguntas = [
            "¿Qué autores hay del Estado Bolívar?",
            "¿Qué obras literarias son de este período?",
            "¿Qué es la literatura guayanesa?",
        ]

    return RelatedQuestionsResponse(questions=preguntas)
