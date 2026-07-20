"""
Motor de búsqueda híbrida GraphRAG para LetraScopio.

Combina búsqueda vectorial (semántica) y full-text (palabras clave)
en Neo4j para encontrar autores, obras, críticas y entidades literarias.
Usa LangChain + Ollama para generar embeddings de consulta y
sintetizar respuestas en lenguaje natural.
"""

import logging
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Any, Dict, List, Optional

from src.database.connection import db
from src.config import Config
from src.busqueda.enriquecimiento import enriquecer_autor, enriquecer_obra
from src.busqueda.formateador import formatear_contexto, construir_metadata_inteligente

try:
    # pyrefly: ignore [missing-import]
    from langchain_ollama import OllamaEmbeddings, ChatOllama
    from langchain_core.prompts import ChatPromptTemplate
except ImportError:
    OllamaEmbeddings = None
    ChatOllama = None
    ChatPromptTemplate = None

# Timeout en segundos para comprobar si Ollama está disponible
_OLLAMA_PROBE_TIMEOUT = 3
# Timeout máximo para generar embedding o sintetizar con LLM
_OLLAMA_REQUEST_TIMEOUT = 180
# Timeout duro (ThreadPoolExecutor) para el paso de síntesis LLM
_LLM_HARD_TIMEOUT = 300


def _ollama_disponible() -> bool:
    """Comprueba en ≤3 s si Ollama está escuchando."""
    try:
        url = f"{Config.OLLAMA_BASE_URL.rstrip('/')}/api/tags"
        req = urllib.request.urlopen(url, timeout=_OLLAMA_PROBE_TIMEOUT)  # noqa: S310
        return req.status == 200
    except Exception:
        return False

logger = logging.getLogger(__name__)

# ─── Configuración de índices ─────────────────────────────────────
# Definidos como constantes para facilitar mantenimiento y evitar
# repeticiones de strings mágicos en el código.

INDICES_FULLTEXT = [
    ("fulltext_autor_names", "Autor"),
    ("fulltext_obra_titles", "Obra"),
    ("fulltext_critica_titles", "Critica"),
    ("fulltext_revista_names", "Revista"),
    ("fulltext_antologia_titles", "Antologia"),
    ("fulltext_agrupacion_names", "Agrupacion"),
    ("fulltext_mitleyenda_titles", "MitoLeyenda"),
    ("fulltext_documento_pdf", "DocumentoPDF"),
    ("fulltext_chunk_texto", "Chunk"),
]

INDICES_VECTORIALES = [
    ("index_autores_vector", "Autor"),
    ("index_obras_vector", "Obra"),
    ("index_criticas_vector", "Critica"),
    ("index_multimedia_vector", "Multimedia"),
    ("index_chunks_vector", "Chunk"),
    ("index_mitos_vector", "MitoLeyenda"),
    ("index_revistas_vector", "Revista"),
    ("index_antologias_vector", "Antologia"),
    ("index_agrupaciones_vector", "Agrupacion"),
]

# Caracteres especiales de Lucene que deben escaparse
_LUCENE_ESPECIALES = set(r'+-&|!(){}[]^"~*?:\/')

# Pesos RRF por tipo según intención detectada
_INTENT_WEIGHTS = {
    "identidad": {"Autor": 1.4, "Obra": 1.0, "Chunk": 0.8, "Critica": 0.9},
    "obra": {"Obra": 1.4, "Autor": 1.0, "Chunk": 1.0, "Critica": 1.1},
    "contenido": {"Chunk": 1.5, "DocumentoPDF": 1.2, "Obra": 1.0, "Autor": 0.9},
    "general": {"Chunk": 1.1, "Autor": 1.0, "Obra": 1.0, "Critica": 1.0},
}


def _escapar_lucene(texto: str) -> str:
    """Escapa caracteres especiales de Lucene en la consulta."""
    return "".join(f"\\{c}" if c in _LUCENE_ESPECIALES else c for c in texto)


def detectar_intencion(query: str) -> str:
    """Heurística ligera: identidad / obra / contenido documental / general."""
    q = (query or "").lower()
    if any(w in q for w in (
        # Acceso a texto / documento
        "página", "pagina", "capítulo", "capitulo", "extracto", "cita",
        "texto del", "en el libro", "pdf",
        # Contenido narrativo y personajes
        "protagonista", "personaje", "personajes", "trama", "argumento",
        "sinopsis", "de qué trata", "de que trata", "qué pasa", "que pasa",
        "qué ocurre", "que ocurre", "historia de", "narra", "narra sobre",
        "cuenta", "cuenta sobre", "relata", "describe",
        # Estructura y elementos literarios
        "final de", "inicio de", "comienzo de", "desenlace", "clímax",
        "climax", "conflicto", "tema de", "motivo",
    )):
        return "contenido"
    if any(w in q for w in ("obra", "novela", "poemario", "cuento", "título", "titulo", "publicó", "publico")):
        return "obra"
    if any(w in q for w in ("quién es", "quien es", "biografía", "biografia", "nació", "nacio", "autor")):
        return "identidad"
    return "general"


def _resultado_key(r: Dict[str, Any]) -> str:
    nodo = r.get("nodo") or {}
    tipo = r.get("tipo") or "?"
    rid = (
        nodo.get("chunk_id")
        or nodo.get("fichaId")
        or nodo.get("doc_id")
        or nodo.get("titulo")
        or nodo.get("nombres")
        or id(nodo)
    )
    return f"{tipo}:{rid}"


def fusionar_rrf(
    listas: List[List[Dict[str, Any]]],
    *,
    k: Optional[int] = None,
    intent: str = "general",
    top_k: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Reciprocal Rank Fusion entre listas (p. ej. fulltext y vectorial).
    score_rrf = sum_i weight(tipo) / (k + rank_i)
    """
    k = k if k is not None else Config.SEARCH_RRF_K
    top_k = top_k if top_k is not None else Config.SEARCH_TOP_K
    weights = _INTENT_WEIGHTS.get(intent) or _INTENT_WEIGHTS["general"]
    scores: Dict[str, float] = {}
    best: Dict[str, Dict[str, Any]] = {}

    for results in listas:
        for rank, r in enumerate(results, start=1):
            key = _resultado_key(r)
            tipo = r.get("tipo") or ""
            w = float(weights.get(tipo, 1.0))
            scores[key] = scores.get(key, 0.0) + w * (1.0 / (k + rank))
            prev = best.get(key)
            if prev is None or (r.get("score") or 0) > (prev.get("score") or 0):
                best[key] = dict(r)

    fused: List[Dict[str, Any]] = []
    for key, rrf in sorted(scores.items(), key=lambda x: x[1], reverse=True):
        item = best[key]
        item = dict(item)
        item["score_raw"] = item.get("score")
        item["score"] = rrf
        item["fuente"] = "rrf"
        item["intent"] = intent
        fused.append(item)
        if len(fused) >= top_k * 2:
            break
    return fused


class GraphRAGSearcher:
    """
    Realiza búsquedas híbridas (vectorial + full-text) en el grafo
    literario de Neo4j y genera respuestas enriquecidas.
    """

    def __init__(self):
        self.db = db
        self.embeddings: Optional[OllamaEmbeddings] = None
        self.llm: Optional[ChatOllama] = None
        self._conexion_verificada = False

        self._inicializar_embeddings()
        self._inicializar_llm()

    def _inicializar_embeddings(self) -> None:
        """Inicializa el generador de embeddings (Ollama)."""
        if not OllamaEmbeddings:
            logger.warning("langchain_ollama no está instalado; búsqueda vectorial deshabilitada.")
            return
        if not _ollama_disponible():
            logger.warning("Ollama no está disponible en %s; búsqueda vectorial deshabilitada.", Config.OLLAMA_BASE_URL)
            return
        try:
            modelo = os.getenv("OLLAMA_EMBEDDING_MODEL", "nomic-embed-text")
            # request_timeout no está soportado en todas las versiones de langchain_ollama;
            # se omite para máxima compatibilidad.
            self.embeddings = OllamaEmbeddings(
                model=modelo,
                base_url=Config.OLLAMA_BASE_URL,
            )
            logger.info("Embeddings conectados: %s en %s", modelo, Config.OLLAMA_BASE_URL)
        except Exception as e:
            logger.error("No se pudo inicializar OllamaEmbeddings: %s", e)

    def _inicializar_llm(self) -> None:
        """Inicializa el modelo de chat para síntesis de respuestas."""
        if not ChatOllama:
            logger.warning("langchain_ollama no está instalado; síntesis LLM deshabilitada.")
            return
        if not _ollama_disponible():
            logger.warning("Ollama no está disponible en %s; síntesis LLM deshabilitada.", Config.OLLAMA_BASE_URL)
            return
        try:
            self.llm = ChatOllama(
                base_url=Config.OLLAMA_BASE_URL,
                model=Config.OLLAMA_MODEL,
                temperature=0,
            )
            logger.info("LLM conectado: %s en %s", Config.OLLAMA_MODEL, Config.OLLAMA_BASE_URL)
        except Exception as e:
            logger.error("No se pudo inicializar ChatOllama: %s", e)

    # ─── Verificación de conexión ─────────────────────────────────

    def _verificar_conexion(self) -> bool:
        """
        Verifica la conexión a Neo4j solo una vez (o tras un fallo previo).
        Evita llamar test_connection() en cada request.
        """
        if self._conexion_verificada:
            return True
        if self.db.test_connection():
            self._conexion_verificada = True
            return True
        return False

    # ─── Búsqueda full-text ───────────────────────────────────────

    def _buscar_fulltext(self, session, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Busca en los índices full-text de Neo4j.
        Retorna nodos que coincidan con la consulta por nombre, título, etc.
        """
        query_escaped = _escapar_lucene(query)
        if not query_escaped.strip():
            return []

        resultados = []

        for index_name, label in INDICES_FULLTEXT:
            try:
                cypher = """
                CALL db.index.fulltext.queryNodes($indexName, $texto_buscar)
                YIELD node, score
                RETURN node, score, labels(node) AS labels
                ORDER BY score DESC
                LIMIT $limit
                """
                records = session.run(
                    cypher,
                    indexName=index_name,
                    texto_buscar=query_escaped,
                    limit=limit,
                )
                for record in records:
                    nodo = dict(record["node"])
                    nodo.pop("embedding", None)
                    resultados.append({
                        "nodo": nodo,
                        "tipo": label,
                        "score": record["score"],
                        "fuente": "fulltext",
                    })
            except Exception as e:
                logger.warning("Error en fulltext %s: %s", index_name, e)

        return resultados

    def _embedding_consulta(self, query: str) -> Optional[List[float]]:
        from src.ingestion.embeddings import generar_embedding

        try:
            executor = ThreadPoolExecutor(max_workers=1)
            future = executor.submit(generar_embedding, query, as_query=True)
            try:
                return future.result(timeout=_OLLAMA_REQUEST_TIMEOUT)
            finally:
                executor.shutdown(wait=False)
        except FuturesTimeoutError:
            logger.warning("Generación de embedding superó %ds.", _OLLAMA_REQUEST_TIMEOUT)
            return None
        except Exception as e:
            logger.error("Error al generar embedding de consulta: %s", e)
            return None

    def _buscar_chunks_de_documento(
        self,
        session,
        doc_id: str,
        query_embedding: List[float],
        *,
        limit: int = 6,
    ) -> List[Dict[str, Any]]:
        """Búsqueda vectorial acotada a un DocumentoPDF concreto."""
        try:
            # Neo4j 5.15 community: filtrar el índice global (no hay vector.similarity.cosine)
            records = session.run(
                """
                CALL db.index.vector.queryNodes('index_chunks_vector', $k, $embedding)
                YIELD node, score
                WITH node, score
                WHERE node.doc_id = $doc_id
                RETURN node, score
                ORDER BY score DESC
                LIMIT $limit
                """,
                k=max(limit * 100, 400),
                embedding=query_embedding,
                doc_id=doc_id,
                limit=limit,
            )
            out = []
            for record in records:
                nodo = dict(record["node"])
                nodo.pop("embedding", None)
                out.append({
                    "nodo": nodo,
                    "tipo": "Chunk",
                    "score": float(record["score"]) + 1.0,  # boost vs hits globales
                    "fuente": "vectorial_doc",
                })
            if out:
                return out

            # Fallback: primeros chunks narrativos del libro (salta portadillas Google)
            rows = session.run(
                """
                MATCH (d:DocumentoPDF {doc_id: $doc_id})-[:TIENE_CHUNK]->(c:Chunk)
                WHERE c.page_start IS NOT NULL AND c.page_start >= 10
                  AND size(coalesce(c.texto, '')) > 80
                RETURN c AS node, 0.5 AS score
                ORDER BY c.page_start, c.order
                LIMIT $limit
                """,
                doc_id=doc_id,
                limit=limit,
            )
            for record in rows:
                nodo = dict(record["node"])
                nodo.pop("embedding", None)
                out.append({
                    "nodo": nodo,
                    "tipo": "Chunk",
                    "score": 1.2,
                    "fuente": "fallback_doc",
                })
            return out
        except Exception as e:
            logger.warning("Error buscando chunks de doc %s: %s", doc_id, e)
            return []

    def _docs_vinculados_a_obras(
        self,
        session,
        resultados: List[Dict[str, Any]],
        query: str,
    ) -> List[str]:
        """Resuelve doc_id de PDFs ligados a obras mencionadas o rankeadas.

        Tres vías de resolución (de mayor a menor confianza):
          1. Relación REFERENCIA_A confirmada (obra vinculada al subir el PDF)
          2. Chunks del PDF que ya aparecieron en los resultados globales
          3. Fallback: nombre del DocumentoPDF contiene palabras de la consulta
        """
        doc_ids: List[str] = []
        ficha_ids = []
        for r in resultados:
            if r.get("tipo") == "Obra":
                fid = (r.get("nodo") or {}).get("fichaId")
                if fid:
                    ficha_ids.append(fid)
            if r.get("tipo") == "Chunk":
                did = (r.get("nodo") or {}).get("doc_id")
                if did and did not in doc_ids:
                    doc_ids.append(did)

        # Vía 1: Obras cuyo título aparece en la pregunta → REFERENCIA_A
        qlow = (query or "").lower()
        try:
            for rec in session.run(
                """
                MATCH (o:Obra)
                WHERE o.titulo IS NOT NULL AND size(o.titulo) > 4
                RETURN o.fichaId AS fid, o.titulo AS titulo
                LIMIT 50
                """
            ):
                titulo = (rec["titulo"] or "").lower()
                if titulo and titulo in qlow:
                    ficha_ids.append(rec["fid"])
        except Exception as e:
            logger.warning("Error resolviendo obras por título: %s", e)

        if ficha_ids:
            try:
                for rec in session.run(
                    """
                    MATCH (d:DocumentoPDF)-[:REFERENCIA_A]->(o:Obra)
                    WHERE o.fichaId IN $fids
                    RETURN DISTINCT d.doc_id AS doc_id
                    """,
                    fids=list(set(ficha_ids)),
                ):
                    if rec["doc_id"] and rec["doc_id"] not in doc_ids:
                        doc_ids.append(rec["doc_id"])
            except Exception as e:
                logger.warning("Error resolviendo DocumentoPDF de obras: %s", e)

        # Vía 3 (fallback): PDFs no vinculados cuyo nombre coincide con palabras
        # significativas de la consulta (≥5 chars). Permite encontrar PDFs huérfanos.
        if not doc_ids:
            palabras = [p for p in qlow.split() if len(p) >= 5]
            if palabras:
                try:
                    for rec in session.run(
                        """
                        MATCH (d:DocumentoPDF)
                        WHERE d.nombre IS NOT NULL
                        RETURN d.doc_id AS doc_id, toLower(d.nombre) AS nombre
                        LIMIT 100
                        """
                    ):
                        nombre_doc = rec["nombre"] or ""
                        if any(p in nombre_doc for p in palabras):
                            if rec["doc_id"] and rec["doc_id"] not in doc_ids:
                                doc_ids.append(rec["doc_id"])
                except Exception as e:
                    logger.warning("Error en fallback por nombre de documento: %s", e)

        return doc_ids


    # ─── Búsqueda vectorial ───────────────────────────────────────

    def _buscar_vectorial(self, session, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Genera el embedding de la consulta (prefijo search_query:) y busca
        los nodos más similares en los índices vectoriales de Neo4j.
        """
        query_embedding = self._embedding_consulta(query)
        if not query_embedding:
            return []

        resultados = []

        for index_name, label in INDICES_VECTORIALES:
            try:
                cypher = """
                CALL db.index.vector.queryNodes($indexName, $limit, $embedding)
                YIELD node, score
                RETURN node, score, labels(node) AS labels
                """
                records = session.run(
                    cypher,
                    indexName=index_name,
                    limit=limit,
                    embedding=query_embedding,
                )
                for record in records:
                    nodo = dict(record["node"])
                    nodo.pop("embedding", None)
                    labels = list(record["labels"] or [])
                    tipo = label if label in labels else (labels[0] if labels else label)
                    resultados.append({
                        "nodo": nodo,
                        "tipo": tipo,
                        "score": record["score"],
                        "fuente": "vectorial",
                    })
            except Exception as e:
                logger.warning("Error en vector %s: %s", index_name, e)

        return resultados

    # ─── Síntesis LLM ────────────────────────────────────────────

    def _sintetizar_respuesta(self, query: str, contexto: str, history: Optional[List[Dict]] = None) -> str:
        """
        Usa el LLM (Ollama) para generar una respuesta en lenguaje
        natural a partir del contexto recuperado del grafo.
        """
        if not self.llm or not ChatPromptTemplate:
            return contexto

        historial_texto = ""
        if history:
            for msg in history[-6:]:
                role = "Usuario" if msg.get("role") == "user" else "Asistente"
                historial_texto += f"{role}: {msg.get('content', '')}\n"

        prompt = ChatPromptTemplate.from_messages([
            ("system", """Eres LetraScopio, un agente experto en literatura venezolana, 
especialmente del Estado Bolívar. Respondes preguntas sobre autores, obras, 
corrientes literarias, revistas, agrupaciones y mitos/leyendas de la región.

REGLAS:
- Responde en español, de forma clara y cálida.
- Usa SOLO el "Contexto recuperado del grafo literario" como fuente de hechos.
- El historial sirve para entender la conversación, NO para atribuir obras a autores.
  No digas que una obra "no es de X" basándote en un autor mencionado antes.
- Si hay FRAGMENTO(s) de un libro/PDF, úsalos como evidencia primaria (personajes, hechos, citas)
  e indica la página cuando aparezca. Responde la pregunta con esos fragmentos.
- Si el contexto asocia una obra a un autor (p. ej. Celestino Peraza), usa ese vínculo;
  no lo sustituyas por otro autor del historial.
- IMPORTANTE: El "Protagonista" o "Personajes" de una obra son los personajes ficticios o
  reales que aparecen EN la obra, NO el autor que la escribió. Nunca confundas al autor
  con el protagonista. Si el contexto no incluye un campo "Protagonista" o "Personajes"
  para la obra, di que no tienes esa información específica en la base de datos.
- Solo di que "no tienes información" o "no está en la base de datos" si el contexto
  no tiene fragmentos ni datos relevantes al tema preguntado.
- Si el contexto tiene datos parciales, preséntalos sin inventar.
- Menciona nombres completos, fechas y lugares cuando estén en el contexto.
- No repitas la pregunta del usuario. Sé conciso (2-4 párrafos máximo)."""),
            ("human", """Historial de conversación (solo referencia dialogal):
{historial}

Contexto recuperado del grafo literario (FUENTE DE VERDAD):
{contexto}

Pregunta del usuario: {query}"""),
        ])

        try:
            cadena = prompt | self.llm

            def _invocar():
                return cadena.invoke({
                    "historial": historial_texto or "Sin historial previo.",
                    "contexto": contexto,
                    "query": query,
                }).content

            executor = ThreadPoolExecutor(max_workers=1)
            future = executor.submit(_invocar)
            try:
                return future.result(timeout=_LLM_HARD_TIMEOUT)
            except FuturesTimeoutError:
                logger.warning("Síntesis LLM superó %ds; devolviendo contexto directo.", _LLM_HARD_TIMEOUT)
                return contexto
            finally:
                executor.shutdown(wait=False)
        except Exception as e:
            logger.error("Error al sintetizar respuesta: %s", e)
            return contexto

    # ─── Preguntas relacionadas ───────────────────────────────────

    @staticmethod
    def _generar_preguntas_relacionadas(datos: dict) -> List[str]:
        """Genera preguntas de seguimiento coherentes con la entidad principal encontrada."""
        preguntas = []

        # --- Obra como foco principal ---
        obra = datos.get("obra")
        if obra and not datos.get("autor") or (obra and datos.get("_primary_tipo") == "Obra"):
            titulo = obra.get("titulo", "la obra")
            preguntas.append(f'¿De qué trata "{titulo}"?')
            autor = datos.get("autor") or {}
            nombre_autor = f"{autor.get('nombres', '')} {autor.get('apellidos', '')}".strip()
            if nombre_autor:
                preguntas.append(f"¿Qué otras obras escribió {nombre_autor}?")
            preguntas.append(f"¿Qué críticas existen sobre \"{titulo}\"?")
            return preguntas[:3]

        # --- Autor como foco principal ---
        autor = datos.get("autor") or {}
        nombre = f"{autor.get('nombres', '')} {autor.get('apellidos', '')}".strip()
        if nombre:
            preguntas.append(f"¿Qué obras escribió {nombre}?")
            if datos.get("agrupaciones"):
                ag = datos["agrupaciones"][0]
                preguntas.append(f"¿Qué fue {ag.get('nombre', 'su agrupación literaria')}?")
            if datos.get("criticas"):
                preguntas.append(f"¿Qué críticas existen sobre {nombre}?")
            elif datos.get("mitos"):
                mito = datos["mitos"][0]
                preguntas.append(f'¿De qué trata "{mito.get("titulo", "el mito")}"?')
            return preguntas[:3]

        # --- Mito/Leyenda como foco ---
        mitos = datos.get("mitos") or []
        if mitos:
            mito = mitos[0]
            titulo_mito = mito.get("titulo", "el mito")
            preguntas.append(f'¿Cuál es el origen de "{titulo_mito}"?')
            preguntas.append("¿Qué otros mitos y leyendas hay en la región?")
            preguntas.append("¿Qué autores escriben sobre mitología guayanesa?")
            return preguntas[:3]

        # --- Crítica como foco ---
        criticas = datos.get("criticas") or []
        if criticas:
            critica = criticas[0]
            titulo_crit = critica.get("titulo", "la crítica")
            preguntas.append(f'¿Quién escribió "{titulo_crit}"?')
            preguntas.append("¿Qué otras críticas literarias existen?")
            preguntas.append("¿Qué autores han sido objeto de crítica literaria?")
            return preguntas[:3]

        # --- Agrupación como foco ---
        agrupaciones = datos.get("agrupaciones") or []
        if agrupaciones:
            ag = agrupaciones[0]
            nombre_ag = ag.get("nombre", "la agrupación")
            preguntas.append(f"¿Quiénes integraban {nombre_ag}?")
            preguntas.append("¿Qué otras agrupaciones literarias existen en Guayana?")
            preguntas.append("¿Qué publicaciones produjo este grupo?")
            return preguntas[:3]

        # --- Fallback genérico ---
        return [
            "¿Qué autores hay del Estado Bolívar?",
            "¿Qué es la literatura guayanesa?",
            "¿Qué agrupaciones literarias existen?",
        ]

    # ─── Punto de entrada principal ───────────────────────────────

    def buscar(self, query: str, history: Optional[List[Dict]] = None) -> Dict[str, Any]:
        """
        Punto de entrada principal. Recibe la consulta del usuario,
        ejecuta búsqueda híbrida y devuelve un JSON listo para el front-end.

        Returns:
            {
                "respuesta_texto": "...",
                "metadata": { ... } | None,
                "relatedQuestions": ["...", "..."]
            }
        """
        if not self._verificar_conexion():
            return {
                "respuesta_texto": "No se pudo conectar a la base de datos Neo4j. Verifica que Docker esté corriendo.",
                "metadata": None,
                "relatedQuestions": [],
            }

        with self.db.driver.session() as session:
            intent = detectar_intencion(query)
            print(f"-> Paso 0: Intención detectada: {intent}")
            print("-> Paso 1: Buscando coincidencias exactas (Full-Text)...")
            resultados_ft = self._buscar_fulltext(session, query, limit=5)
            print("-> Paso 2: Generando Embedding y buscando similitudes (Vectorial)...")
            resultados_vec = self._buscar_vectorial(session, query, limit=5)

            # Ordenar por score real antes de RRF (los índices se concatenan sin orden global)
            resultados_ft = sorted(resultados_ft, key=lambda x: float(x.get("score") or 0), reverse=True)
            resultados_vec = sorted(resultados_vec, key=lambda x: float(x.get("score") or 0), reverse=True)

            # Si la pregunta apunta a una obra con PDF, buscar chunks SOLO de ese libro
            scoped: List[Dict[str, Any]] = []
            docs = self._docs_vinculados_a_obras(session, resultados_ft + resultados_vec, query)
            if docs and intent in {"contenido", "obra", "general"}:
                emb = self._embedding_consulta(query)
                if emb:
                    for doc_id in docs[:2]:
                        scoped.extend(
                            self._buscar_chunks_de_documento(session, doc_id, emb, limit=6)
                        )
                    print(f"-> Paso 2b: Chunks acotados a libro(s): {len(scoped)} de {docs[:2]}")

            # 2. Fusión RRF + deduplicación / diversidad por documento
            fused = fusionar_rrf(
                [resultados_ft, resultados_vec, scoped] if scoped else [resultados_ft, resultados_vec],
                intent=intent,
            )
            max_chunks_doc = 5 if intent == "contenido" else 2
            unicos = self._deduplicar_resultados(fused, max_chunks_por_doc=max_chunks_doc)[: Config.SEARCH_TOP_K]

            if not unicos:
                return {
                    "respuesta_texto": "No encontré información sobre ese tema en la base de datos. "
                                       "Intenta con otro autor, obra o tema literario del Estado Bolívar.",
                    "metadata": None,
                    "relatedQuestions": [
                        "¿Qué autores hay del Estado Bolívar?",
                        "¿Qué es el grupo literario Guayana?",
                    ],
                    "fuentes": [],
                }

            # 3–4. Enriquecer: en preguntas de contenido priorizar chunks del libro
            print("-> Paso 3: Enriqueciendo la información encontrada...")
            enrich_n = max(1, Config.SEARCH_ENRICH_TOP_N)
            datos_enriquecidos: Dict[str, Any] = {}
            chunks_ctx: List[Dict] = []
            candidatos = unicos[:enrich_n]
            if intent == "contenido":
                # Primero chunks; la Obra solo aporta título/autor sin bio completa
                candidatos = sorted(
                    unicos[: max(enrich_n + 3, 6)],
                    key=lambda r: 0 if r["tipo"] == "Chunk" else (1 if r["tipo"] == "Obra" else 2),
                )[:enrich_n]

            # Tipo del resultado mejor rankeado (para decidir la metadata)
            primary_tipo = unicos[0]["tipo"] if unicos else "general"

            for cand in candidatos:
                if intent == "contenido" and cand["tipo"] == "Obra":
                    from src.busqueda.enriquecimiento import enriquecer_obra
                    parcial = enriquecer_obra(session, cand["nodo"])
                else:
                    parcial = self._enriquecer_por_tipo(session, cand["tipo"], cand["nodo"])
                if not datos_enriquecidos:
                    datos_enriquecidos = dict(parcial)
                else:
                    for key in ("chunks", "obras", "criticas", "agrupaciones", "mitos", "multimedia"):
                        if key in parcial:
                            datos_enriquecidos.setdefault(key, [])
                            if isinstance(parcial[key], list):
                                datos_enriquecidos[key].extend(parcial[key])
                    if parcial.get("obra") and not datos_enriquecidos.get("obra"):
                        datos_enriquecidos["obra"] = parcial["obra"]
                    if parcial.get("autor") and not datos_enriquecidos.get("autor"):
                        datos_enriquecidos["autor"] = parcial["autor"]
                if cand["tipo"] == "Chunk":
                    chunks_ctx.append(self._enriquecer_chunk(session, cand["nodo"]))

            extras = [r for r in unicos if r["tipo"] == "Chunk"]
            for r in extras:
                enc = self._enriquecer_chunk(session, r["nodo"])
                # dedupe por chunk_id
                cid = (enc.get("chunk") or {}).get("chunk_id") or enc.get("texto", "")[:40]
                if not any(
                    ((x.get("chunk") or {}).get("chunk_id") == cid) or (x is enc)
                    for x in chunks_ctx
                ):
                    chunks_ctx.append(enc)
            if chunks_ctx:
                datos_enriquecidos["chunks"] = chunks_ctx[:6]

            # Guardar el tipo primario para que las preguntas relacionadas lo usen
            datos_enriquecidos["_primary_tipo"] = primary_tipo

            # Construir metadata de forma inteligente: muestra la tarjeta del tipo
            # de entidad realmente encontrada, no siempre la del autor.
            # En intent "contenido" con chunks presentes no mostramos tarjeta lateral.
            if intent == "contenido" and chunks_ctx:
                metadata = None
            else:
                metadata = construir_metadata_inteligente(datos_enriquecidos, primary_tipo)

            # 5. Formatear contexto y sintetizar respuesta
            contexto = formatear_contexto(datos_enriquecidos)
            print("-> Paso 4: Redactando respuesta con Inteligencia Artificial (por favor espera)...")
            # Historial contaminaba atribuciones (p. ej. Jean Aristeguieta vs Peraza)
            hist_para_llm = None if (intent == "contenido" and chunks_ctx) else history
            respuesta_texto = self._sintetizar_respuesta(query, contexto, hist_para_llm)

            # 6. Generar preguntas relacionadas y fuentes citables
            preguntas = self._generar_preguntas_relacionadas(datos_enriquecidos)
            fuentes = self._construir_fuentes(unicos[:8])

            print("-> Paso 5: ¡Proceso finalizado! Enviando resultados al cliente.")

            return {
                "respuesta_texto": respuesta_texto,
                "metadata": metadata,
                "relatedQuestions": preguntas,
                "fuentes": fuentes,
                "ranking_debug": {
                    "intent": intent,
                    "n_fulltext": len(resultados_ft),
                    "n_vectorial": len(resultados_vec),
                    "n_fused": len(unicos),
                },
            }

    @staticmethod
    def _deduplicar_resultados(
        todos: List[Dict],
        *,
        max_chunks_por_doc: int = 2,
    ) -> List[Dict]:
        """
        Deduplica por fichaId/chunk_id/doc_id y limita chunks por documento
        para que un PDF largo no desplace todas las demás fuentes.
        """
        vistos: set = set()
        chunks_por_doc: Dict[str, int] = {}
        unicos: List[Dict] = []
        for r in sorted(todos, key=lambda x: x["score"], reverse=True):
            nodo = r["nodo"]
            tipo = r["tipo"]
            if tipo == "Chunk":
                doc_id = nodo.get("doc_id") or "sin_doc"
                if chunks_por_doc.get(doc_id, 0) >= max_chunks_por_doc:
                    continue
                key = nodo.get("chunk_id") or f"chunk:{nodo.get('order')}:{doc_id}"
                if key in vistos:
                    continue
                vistos.add(key)
                chunks_por_doc[doc_id] = chunks_por_doc.get(doc_id, 0) + 1
                unicos.append(r)
                continue

            fid = nodo.get("fichaId") or nodo.get("doc_id")
            if fid is None:
                unicos.append(r)
            elif fid not in vistos:
                vistos.add(fid)
                unicos.append(r)
        return unicos

    @staticmethod
    def _construir_fuentes(resultados: List[Dict]) -> List[Dict[str, Any]]:
        fuentes = []
        for r in resultados:
            nodo = r["nodo"]
            tipo = r["tipo"]
            doc_id = nodo.get("doc_id")
            enlace = None
            if doc_id:
                enlace = f"/api/documentos/{doc_id}/archivo"
            if tipo == "Chunk":
                fuentes.append({
                    "tipo": "Chunk",
                    "doc_id": doc_id,
                    "nombre": nodo.get("source_file") or nodo.get("doc_id"),
                    "page_start": nodo.get("page_start"),
                    "page_end": nodo.get("page_end"),
                    "fragmento": (nodo.get("texto") or "")[:280],
                    "score": r.get("score"),
                    "enlace": enlace,
                })
            elif tipo == "DocumentoPDF":
                fuentes.append({
                    "tipo": "DocumentoPDF",
                    "doc_id": doc_id,
                    "nombre": nodo.get("nombre"),
                    "page_start": None,
                    "page_end": None,
                    "fragmento": None,
                    "score": r.get("score"),
                    "enlace": enlace,
                })
            else:
                fuentes.append({
                    "tipo": tipo,
                    "doc_id": doc_id,
                    "nombre": (
                        nodo.get("nombre")
                        or nodo.get("titulo")
                        or f"{nodo.get('nombres', '')} {nodo.get('apellidos', '')}".strip()
                        or nodo.get("fichaId")
                    ),
                    "page_start": None,
                    "page_end": None,
                    "fragmento": None,
                    "score": r.get("score"),
                    "enlace": enlace,
                })
        return fuentes

    def _enriquecer_chunk(self, session, nodo_chunk: dict) -> dict:
        """Recupera DocumentoPDF o entidad ficha padre, vecinos y entidad literaria."""
        chunk = dict(nodo_chunk)
        chunk.pop("embedding", None)
        doc_id = chunk.get("doc_id")
        chunk_id = chunk.get("chunk_id")
        documento = None
        vecinos = []
        entidad = None
        try:
            if doc_id:
                rec = session.run(
                    """
                    MATCH (d:DocumentoPDF {doc_id: $doc_id})
                    OPTIONAL MATCH (d)-[:REFERENCIA_A]->(e)
                    RETURN d, e
                    LIMIT 1
                    """,
                    doc_id=doc_id,
                ).single()
                if rec and rec["d"]:
                    documento = dict(rec["d"])
                if rec and rec["e"]:
                    entidad = dict(rec["e"])
                    entidad.pop("embedding", None)

                order = chunk.get("order")
                if order is not None:
                    rows = session.run(
                        """
                        MATCH (d:DocumentoPDF {doc_id: $doc_id})-[:TIENE_CHUNK]->(c:Chunk)
                        WHERE c.order >= $order - 1 AND c.order <= $order + 1
                        RETURN c ORDER BY c.order
                        """,
                        doc_id=doc_id,
                        order=order,
                    )
                    for row in rows:
                        c = dict(row["c"])
                        c.pop("embedding", None)
                        vecinos.append(c)
            elif chunk_id:
                # Chunks de ficha (sin DocumentoPDF): padre Autor/Mito/Revista
                rec = session.run(
                    """
                    MATCH (e)-[:TIENE_CHUNK]->(c:Chunk {chunk_id: $chunk_id})
                    RETURN e, labels(e) AS labels
                    LIMIT 1
                    """,
                    chunk_id=chunk_id,
                ).single()
                if rec and rec["e"]:
                    entidad = dict(rec["e"])
                    entidad.pop("embedding", None)
        except Exception as e:
            logger.warning("Error enriqueciendo chunk: %s", e)

        return {
            "chunk": chunk,
            "documento": documento,
            "vecinos": vecinos,
            "entidad": entidad,
            "page_start": chunk.get("page_start"),
            "page_end": chunk.get("page_end"),
            "source_file": chunk.get("source_file") or (documento or {}).get("nombre"),
            "texto": chunk.get("texto"),
            "method": chunk.get("method"),
        }

    def _enriquecer_por_tipo(self, session, tipo: str, nodo: dict) -> dict:
        """Despacha el enriquecimiento según el tipo de nodo encontrado."""
        if tipo == "Autor":
            return enriquecer_autor(session, nodo)

        elif tipo == "Obra":
            datos_obra = enriquecer_obra(session, nodo)
            # Devuelve la obra como foco principal, con el autor como contexto.
            # No hace pivot al autor para no perder la información de la obra.
            resultado = {
                "obra": nodo,
                "obras": [nodo],
                "multimedia": datos_obra.get("multimedia", []),
            }
            if datos_obra.get("autor"):
                resultado["autor"] = datos_obra["autor"]
            return resultado

        elif tipo == "Critica":
            return self._enriquecer_desde_critica(session, nodo)

        elif tipo == "Agrupacion":
            return {"agrupaciones": [nodo]}

        elif tipo == "MitoLeyenda":
            return {"mitos": [nodo]}

        elif tipo == "Multimedia":
            return self._enriquecer_desde_multimedia(session, nodo)

        elif tipo == "Chunk":
            enriquecido = self._enriquecer_chunk(session, nodo)
            # Incluir la entidad vinculada como contexto sin pivotar el foco al autor
            entidad = enriquecido.get("entidad")
            base: Dict[str, Any] = {
                "chunks": [enriquecido],
                "documento": enriquecido.get("documento"),
            }
            if entidad:
                labels = []
                try:
                    lab = session.run(
                        "MATCH (n {fichaId: $fid}) RETURN labels(n) AS labels LIMIT 1",
                        fid=entidad.get("fichaId"),
                    ).single()
                    labels = list(lab["labels"]) if lab else []
                except Exception:
                    labels = []
                # Guardar la entidad en la clave correcta sin reemplazar el foco
                if "Autor" in labels:
                    base["autor"] = entidad
                elif "Obra" in labels:
                    base["obra"] = entidad
                    base["obras"] = [entidad]
                elif "MitoLeyenda" in labels:
                    base["mitos"] = [entidad]
            return base

        elif tipo == "DocumentoPDF":
            return {"documento": nodo}

        else:
            # Revista, Antologia, etc.
            return {tipo.lower(): [nodo]}

    def _enriquecer_desde_critica(self, session, nodo_critica: dict) -> dict:
        """
        Retorna la crítica como foco principal.
        El autor asociado se incluye como contexto, sin hacer pivot completo a su ficha.
        """
        resultado: Dict[str, Any] = {"criticas": [nodo_critica]}
        try:
            records = session.run(
                """
                MATCH (c:Critica {fichaId: $fichaId})-[:CRITICA_DE]->(a:Autor)
                RETURN a LIMIT 1
                """,
                fichaId=nodo_critica.get("fichaId"),
            )
            record = records.single()
            if record:
                autor_nodo = dict(record["a"])
                autor_nodo.pop("embedding", None)
                # El autor es contexto, no reemplaza la crítica como foco
                resultado["autor"] = autor_nodo
        except Exception as e:
            logger.warning("Error al enriquecer desde crítica: %s", e)
        return resultado

    def _enriquecer_desde_multimedia(self, session, nodo_multimedia: dict) -> dict:
        """
        Retorna el nodo multimedia como foco principal.
        La entidad vinculada (autor u obra) se incluye como contexto.
        """
        resultado: Dict[str, Any] = {"multimedia": [nodo_multimedia]}
        try:
            # Primero intentar vinculación con Autor
            rec_autor = session.run(
                """
                MATCH (m:Multimedia {fichaId: $fichaId})-[:ASOCIADA_A]->(a:Autor)
                RETURN a LIMIT 1
                """,
                fichaId=nodo_multimedia.get("fichaId"),
            ).single()
            if rec_autor:
                autor_nodo = dict(rec_autor["a"])
                autor_nodo.pop("embedding", None)
                resultado["autor"] = autor_nodo
                return resultado
            # Si no hay autor, intentar vinculación con Obra
            rec_obra = session.run(
                """
                MATCH (m:Multimedia {fichaId: $fichaId})-[:ASOCIADA_A]->(o:Obra)
                RETURN o LIMIT 1
                """,
                fichaId=nodo_multimedia.get("fichaId"),
            ).single()
            if rec_obra:
                obra_nodo = dict(rec_obra["o"])
                obra_nodo.pop("embedding", None)
                resultado["obra"] = obra_nodo
        except Exception as e:
            logger.warning("Error al enriquecer desde multimedia: %s", e)
        return resultado
