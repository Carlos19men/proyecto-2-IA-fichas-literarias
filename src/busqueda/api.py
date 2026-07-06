"""
API REST de LetraScopio — Backend FastAPI.

Expone el endpoint POST /api/chat para que el front-end en Next.js
envíe la pregunta del usuario y reciba la respuesta enriquecida
con datos del grafo literario en Neo4j.
"""

import logging
import sys
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ValidationError
from typing import List, Optional

from src.busqueda.buscador import GraphRAGSearcher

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

class ChatResponse(BaseModel):
    respuesta_texto: str
    metadata: Optional[ChatMetadata] = None
    relatedQuestions: List[str] = []


# ─── Endpoints ────────────────────────────────────────────────────

@app.get("/")
def root():
    """Health check — verifica que el servidor está vivo."""
    return {"status": "ok", "service": "LetraScopio API", "version": "0.1.0"}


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
MAX_CARACTERES_FICHA = 40_000

MENSAJE_TEXTO_MUY_LARGO = (
    "El documento tiene {n} caracteres: es demasiado largo para ser una ficha "
    "(parece un libro u obra completa digitalizada). Este flujo extrae fichas de 1-3 páginas. "
    "Sube el documento de la ficha; el libro puede adjuntarse como multimedia (PDF) del grupo."
)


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
    contenido = await archivo.read()
    texto = extraer_texto_de_documento(archivo.filename or "documento.docx", contenido)
    return {"texto": texto, "nombre": archivo.filename}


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


class GenerarFichaGrupoRequest(BaseModel):
    archivos: List[ArchivoGrupoRequest]
    multimedia: List[MultimediaGrupoRequest] = []
    modelo: str = "llama3"
    nombre_autor: Optional[str] = None


@app.post("/api/generar-ficha-grupo")
def generar_ficha_grupo(request: GenerarFichaGrupoRequest):
    """
    Recibe varios archivos de texto que el usuario agrupó como una sola entidad
    (ej. biografía + crítica del mismo autor) y devuelve UNA sola ficha fusionada,
    en vez de una ficha por archivo. Los archivos multimedia del grupo (fotos,
    audio, video) se adjuntan a la ficha resultante sin generar texto para el LLM.

    La respuesta incluye `conflictos`: campos donde dos archivos del grupo
    aportaron valores distintos (nunca se descartan en silencio).
    """
    from src.ingestion.extractor import extraer_json_de_ficha
    from src.ingestion.markdown_parser import complementar_desde_markdown
    from src.ingestion.merger import adjuntar_multimedia, fusionar_fichas, tipo_multimedia_por_extension

    if not request.archivos:
        raise HTTPException(status_code=422, detail="El grupo no contiene archivos de texto.")

    fichas_con_origen = []
    archivos_fallidos: list[dict[str, str]] = []
    for archivo in request.archivos:
        if len((archivo.texto or "").strip()) < 20:
            archivos_fallidos.append(
                {
                    "archivo": archivo.nombre,
                    "error": "El archivo no tiene texto suficiente para extraer una ficha "
                    "(puede ser un PDF escaneado o un documento vacío).",
                }
            )
            continue
        if len(archivo.texto) > MAX_CARACTERES_FICHA:
            archivos_fallidos.append(
                {
                    "archivo": archivo.nombre,
                    "error": MENSAJE_TEXTO_MUY_LARGO.format(n=len(archivo.texto)),
                }
            )
            continue
        try:
            ficha = extraer_json_de_ficha(archivo.texto, modelo=request.modelo)
            ficha = complementar_desde_markdown(ficha, archivo.texto)
            fichas_con_origen.append((archivo.nombre, ficha))
        except Exception as e:
            archivos_fallidos.append({"archivo": archivo.nombre, "error": str(e)})

    if not fichas_con_origen:
        raise HTTPException(
            status_code=422,
            detail=f"Ningún archivo del grupo pudo procesarse. Errores: {archivos_fallidos}",
        )

    resultado = fusionar_fichas(fichas_con_origen)
    resultado.archivos_fallidos = archivos_fallidos

    if request.nombre_autor and resultado.ficha.autor is not None and (
        not resultado.ficha.autor.nombres or resultado.ficha.autor.nombres.lower() in ("desconocido", "")
    ):
        partes = request.nombre_autor.strip().split(maxsplit=1)
        resultado.ficha.autor.nombres = partes[0]
        resultado.ficha.autor.apellidos = partes[1] if len(partes) > 1 else ""
        resultado.ficha.autor.nombre_completo = request.nombre_autor.strip()

    if request.multimedia:
        items = [
            {"nombre": m.nombre, "tipo": m.tipo or tipo_multimedia_por_extension(m.nombre)}
            for m in request.multimedia
        ]
        resultado.ficha = adjuntar_multimedia(resultado.ficha, items)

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
    from src.database.insertor import insertar_ficha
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

    with db.driver.session() as session:
        ficha_id = insertar_ficha(ficha_obj, session)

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
    """
    history_dicts = [{"role": m.role, "content": m.content} for m in request.history]

    resultado = searcher.buscar(
        query=request.query,
        history=history_dicts,
    )

    return ChatResponse(
        respuesta_texto=resultado["respuesta_texto"],
        metadata=ChatMetadata(**resultado["metadata"]) if resultado.get("metadata") else None,
        relatedQuestions=resultado.get("relatedQuestions", []),
    )
