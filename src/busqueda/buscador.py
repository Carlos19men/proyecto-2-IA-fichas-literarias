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
from src.busqueda.enriquecimiento import (
    enriquecer_antologia,
    enriquecer_autor,
    enriquecer_mito,
    enriquecer_obra,
    merge_enriquecimiento_acotado,
)
from src.busqueda.entidad_primaria import (
    entidades_permitidas_para_imagenes,
    resolver_entidad_primaria,
)
from src.busqueda.formateador import formatear_contexto, construir_metadata_autor
from src.busqueda.intencion import (
    ROL_GENERAL,
    ROL_TEMATICO,
    ROLES_ESTRICTOS,
    detectar_intencion,
    detectar_rol,
)
from src.busqueda.normalizacion import contiene_mencion, etiqueta_nodo, normalizar_respuesta_listas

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
    "identidad": {"Autor": 1.4, "Obra": 1.0, "Chunk": 0.8, "Critica": 0.9, "Antologia": 0.9},
    "obra": {"Obra": 1.4, "Antologia": 1.35, "Autor": 1.0, "Chunk": 1.0, "Critica": 1.1},
    "contenido": {"Chunk": 1.5, "DocumentoPDF": 1.2, "Obra": 1.0, "Autor": 0.9},
    "mito": {"MitoLeyenda": 1.6, "Chunk": 1.0, "Autor": 0.7, "Obra": 0.7},
    "general": {"Chunk": 1.1, "Autor": 1.0, "Obra": 1.0, "Critica": 1.0, "MitoLeyenda": 1.0, "Antologia": 1.0},
}


def filtrar_resultados_para_fuentes(
    resultados: List[Dict[str, Any]],
    *,
    ficha_ids_permitidos: Optional[set] = None,
    doc_ids_permitidos: Optional[set] = None,
    tipos_excluidos: Optional[set] = None,
    max_n: int = 8,
) -> List[Dict[str, Any]]:
    """
    Acota candidatos de fuentes a la entidad principal y su evidencia.
    Evita críticas/mitos/autores ajenos que solo aparecieron por RRF.
    """
    fids = set(ficha_ids_permitidos or set())
    docs = set(doc_ids_permitidos or set())
    excluidos = set(tipos_excluidos or {"Multimedia"})
    if not fids and not docs:
        # Sin ancla: devolver solo el primero no excluido (mejor que contaminar)
        out = [r for r in resultados if r.get("tipo") not in excluidos][:1]
        return out

    filtrados: List[Dict[str, Any]] = []
    for r in resultados:
        tipo = r.get("tipo") or ""
        if tipo in excluidos:
            continue
        nodo = r.get("nodo") or {}
        if tipo in {"Chunk", "DocumentoPDF"}:
            doc_id = nodo.get("doc_id")
            if docs and doc_id and doc_id in docs:
                filtrados.append(r)
            continue
        fid = nodo.get("fichaId")
        if fid and fid in fids:
            filtrados.append(r)
            continue
    if filtrados:
        return filtrados[:max_n]
    # Fallback: primaria ya debería estar en resultados; tomar primer match de tipo literario
    for r in resultados:
        if r.get("tipo") not in excluidos and (r.get("nodo") or {}).get("fichaId") in fids:
            return [r]
    return [r for r in resultados if r.get("tipo") not in excluidos][:1]


def _recolectar_ids_fuentes_permitidos(
    primaria: Optional[Dict[str, Any]],
    datos: Dict[str, Any],
    *,
    ficha_conectados: Optional[set] = None,
    ficha_mencionados: Optional[set] = None,
) -> tuple:
    """fichaIds y doc_ids ligados a la respuesta acotada."""
    fids: set = set(ficha_conectados or set()) | set(ficha_mencionados or set())
    if primaria:
        if primaria.get("fichaId"):
            fids.add(primaria["fichaId"])
        for eid in primaria.get("evidence_ids") or []:
            if eid:
                fids.add(eid)
        autor_rel = primaria.get("autor_relacionado") or {}
        if autor_rel.get("fichaId"):
            fids.add(autor_rel["fichaId"])

    for key in ("autor", "obra", "antologia", "mito", "documento"):
        nodo = datos.get(key)
        if isinstance(nodo, dict):
            if nodo.get("fichaId"):
                fids.add(nodo["fichaId"])
            if nodo.get("doc_id"):
                # doc_ids se recogen aparte
                pass

    for key in ("obras", "antologias", "mitos", "criticas", "revistas", "agrupaciones"):
        for nodo in datos.get(key) or []:
            if isinstance(nodo, dict) and nodo.get("fichaId"):
                fids.add(nodo["fichaId"])

    docs: set = set()
    if isinstance(datos.get("documento"), dict) and datos["documento"].get("doc_id"):
        docs.add(datos["documento"]["doc_id"])
    for ch in datos.get("chunks") or []:
        if not isinstance(ch, dict):
            continue
        doc_id = (
            ch.get("doc_id")
            or (ch.get("chunk") or {}).get("doc_id")
            or (ch.get("documento") or {}).get("doc_id")
        )
        if doc_id:
            docs.add(doc_id)
    return fids, docs


def _escapar_lucene(texto: str) -> str:
    """Escapa caracteres especiales de Lucene en la consulta."""
    return "".join(f"\\{c}" if c in _LUCENE_ESPECIALES else c for c in texto)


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
    
    def _obtener_llm(self) -> Optional[Any]:
        """Obtiene o re-inicializa el LLM de forma perezosa si no estaba disponible al arrancar."""
        if self.llm is not None:
            return self.llm
        self._inicializar_llm()
        return self.llm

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
        """Resuelve doc_id de PDFs ligados a obras mencionadas o rankeadas."""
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

        # Obras cuyo título aparece en la pregunta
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

    def generar_preguntas_con_llm(self, query: str, answer: str) -> List[str]:
        """
        Usa el LLM para generar 3 preguntas de seguimiento relevantes
        basadas en la pregunta del usuario y la respuesta del asistente.
        Si el LLM no está disponible, devuelve lista vacía para que el
        frontend use las preguntas estáticas como fallback.
        """
        if not self.llm or not ChatPromptTemplate:
            return []

        prompt = ChatPromptTemplate.from_messages([
            ("system", """Eres un asistente experto en literatura venezolana del Estado Bolívar.
Tu tarea es generar exactamente 3 preguntas de seguimiento breves y específicas
que un usuario podría querer hacer después de recibir la respuesta que se te indica.

REGLAS:
- Devuelve SOLO las 3 preguntas, una por línea, numeradas (1. 2. 3.)
- Cada pregunta debe ser concisa (máximo 12 palabras)
- Las preguntas deben profundizar en el tema, no repetir lo ya preguntado
- Escríbelas en español venezolano estándar (sin voseo)
- No añadas introducción, explicación ni texto extra"""),
            ("human", """Pregunta del usuario: {query}

Respuesta del asistente:
{answer}

Genera 3 preguntas de seguimiento:"""),
        ])

        try:
            cadena = prompt | self.llm

            def _invocar():
                return cadena.invoke({
                    "query": query,
                    "answer": answer[:800],  # limitar contexto para velocidad
                }).content

            executor = ThreadPoolExecutor(max_workers=1)
            future = executor.submit(_invocar)
            try:
                raw = future.result(timeout=30)  # timeout corto: solo 3 preguntas
            except FuturesTimeoutError:
                logger.warning("Timeout generando preguntas relacionadas con LLM.")
                return []
            finally:
                executor.shutdown(wait=False)

            # Parsear "1. Pregunta\n2. Pregunta\n3. Pregunta"
            preguntas = []
            for line in raw.strip().splitlines():
                line = line.strip()
                # Remover numeración: "1. ", "1) ", etc.
                import re
                line = re.sub(r"^\d+[\.\)]\s*", "", line).strip()
                if line and len(line) > 5:
                    preguntas.append(line)
            return preguntas[:3]

        except Exception as e:
            logger.error("Error generando preguntas con LLM: %s", e)
            return []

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
- Si el contexto marca ENTIDAD PRIMARIA de tipo Autor/Obra/Mito/Antología,
  responde priorizando esa entidad y sus evidencias (autor/compilador solo si aparece ligado a ella).
- Si el contexto marca modo TEMÁTICO o MULTI (varias obras / evidencias del tema),
  lista las obras y evidencias relevantes que aparezcan; no te limites a un solo autor
  salvo que el contexto solo tenga uno. Puedes enumerar títulos con autor cuando conste.
- No mezcles biografías ni obras de otras personas presentes en el historial.
- El historial sirve para entender la conversación, NO para atribuir obras a autores.
  No digas que una obra "no es de X" basándote en un autor mencionado antes.
- Si hay FRAGMENTO(s) de un libro/PDF, úsalos como evidencia primaria (personajes, hechos, citas)
  e indica la página cuando aparezca. Responde la pregunta con esos fragmentos.
- Si el contexto asocia una obra/antología a un autor o compilador, usa ese vínculo;
  no lo sustituyas por otro autor del historial.
- Para mitos/leyendas, usa el texto/descripcion del mito; no inventes un autor ajeno.
- Solo di que "no tienes información" o "no está en la base de datos" si el contexto
  no tiene fragmentos ni datos relevantes al tema preguntado.
- Si el contexto tiene datos parciales, preséntalos sin inventar.
- Menciona nombres completos, fechas y lugares cuando estén en el contexto.
- No repitas la pregunta del usuario. Sé conciso (2-4 párrafos máximo; en listas temáticas
  puedes usar viñetas breves).
- FORMATO Markdown (obligatorio en la UI):
  - Títulos de obras, antologías y mitos en **negrita** (ej. **Los piratas de la sabana**).
  - Si enumeras varias obras o ítems, usa una lista con guiones `- ` y UN ítem por línea.
  - Puedes usar cursiva (*texto*) con moderación. No uses HTML.
- Si usas una lista con viñetas (• o -), CADA ítem debe ir en su propia línea
  (salto de línea antes de cada viñeta). Nunca escribas varias viñetas en el mismo renglón."""),
            ("human", """Historial de conversación (solo referencia dialogal):
{historial}

Contexto recuperado del grafo literario (FUENTE DE VERDAD):
{contexto}

Pregunta del usuario: {query}"""),
        ])

        llm = self._obtener_llm()
        if not llm:
            logger.warning("LLM no disponible (Ollama); devolviendo contexto directo.")
            return contexto

        try:
            cadena = prompt | llm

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
            logger.error("Error al sintetizar respuesta con LLM: %s", e)
            return contexto

    # ─── Preguntas relacionadas ───────────────────────────────────

    @staticmethod
    def _generar_preguntas_relacionadas(datos: dict) -> List[str]:
        """Genera preguntas de seguimiento basadas en los datos encontrados."""
        preguntas = []
        autor = datos.get("autor") or {}
        nombre = f"{autor.get('nombres', '')} {autor.get('apellidos', '')}".strip()

        if nombre:
            preguntas.append(f"¿Qué obras escribió {nombre}?")
            if datos.get("agrupaciones"):
                ag = datos["agrupaciones"][0]
                preguntas.append(f"¿Qué fue {ag.get('nombre', 'su agrupación literaria')}?")
            if datos.get("criticas"):
                preguntas.append(f"¿Qué críticas existen sobre {nombre}?")
            if datos.get("mitos"):
                mito = datos["mitos"][0]
                preguntas.append(f'¿De qué trata "{mito.get("titulo", "el mito")}"?')

        if not preguntas:
            preguntas = [
                "¿Qué autores hay del Estado Bolívar?",
                "¿Qué es la literatura guayanesa?",
                "¿Qué agrupaciones literarias existen?",
            ]

        return preguntas[:3]

    def _reescribir_consulta(self, query: str, history: List[Dict]) -> str:
        """Reescribe la consulta usando el historial para hacerla independiente."""
        if not self.llm or not ChatPromptTemplate or not history:
            return query
            
        # Si la consulta es larga, probablemente ya tenga contexto
        if len(query.split()) > 10:
            return query

        prompt = ChatPromptTemplate.from_messages([
            ("system", """Dada la historia de chat y la última pregunta del usuario, reescribe la última pregunta para que sea independiente y contenga los nombres propios completos de los que se está hablando.
REGLAS:
- NO respondas la pregunta.
- DEVUELVE ÚNICAMENTE la pregunta reescrita, sin introducciones ni comillas.
- NO uses bloques de código markdown ni backticks (```).
- Si la pregunta ya es clara y tiene el sujeto, devuélvela tal cual."""),
            ("human", "Historia:\n{historial}\n\nPregunta: {query}\nPregunta independiente:")
        ])
        
        historial_texto = ""
        for msg in history[-4:]:
            role = "Usuario" if msg.get("role") == "user" else "Asistente"
            historial_texto += f"{role}: {msg.get('content', '')}\n"
            
        try:
            cadena = prompt | self.llm
            def _invocar():
                return cadena.invoke({"historial": historial_texto, "query": query}).content.strip()
            
            executor = ThreadPoolExecutor(max_workers=1)
            future = executor.submit(_invocar)
            try:
                reescrita = future.result(timeout=5.0)
                # Limpiar comillas si el LLM las puso
                reescrita = reescrita.strip('"\'')
                if reescrita and len(reescrita) > 3:
                    print(f"-> Consulta reescrita por LLM: '{query}' -> '{reescrita}'")
                    return reescrita
            except FuturesTimeoutError:
                logger.warning("Timeout reescribiendo consulta.")
            finally:
                executor.shutdown(wait=False)
        except Exception as e:
            logger.warning("Error reescribiendo consulta: %s", e)
            
        return query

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
                "fuentes": [],
                "imagenes_relacionadas": [],
            }

        search_query = self._reescribir_consulta(query, history) if history else query

        with self.db.driver.session() as session:
            rol = detectar_rol(search_query)
            
            # --- INTERCEPTAR CONSULTAS DE CATÁLOGO GLOBAL ---
            if rol in {"lista_autores", "lista_obras", "lista_mitos", "lista_revistas", "lista_agrupaciones", "lista_antologias"}:
                query_cypher = ""
                titulo = ""
                if rol == "lista_autores":
                    query_cypher = "MATCH (a:Autor) RETURN a.nombres AS n, a.apellidos AS ap ORDER BY n LIMIT 100"
                    titulo = "¡Claro! Aquí tienes la lista de los **autores** que tengo registrados en mi base de datos (mostrando hasta 100):\n"
                elif rol == "lista_obras":
                    query_cypher = "MATCH (o:Obra) WHERE o.titulo IS NOT NULL RETURN o.titulo AS n, '' AS ap ORDER BY n LIMIT 100"
                    titulo = "¡Por supuesto! Estas son las **obras literarias** que conozco actualmente (mostrando hasta 100):\n"
                elif rol == "lista_mitos":
                    query_cypher = "MATCH (m:MitoLeyenda) RETURN m.nombre AS n, '' AS ap ORDER BY n LIMIT 100"
                    titulo = "¡Con gusto! Estos son los **mitos y leyendas** de los que tengo información (mostrando hasta 100):\n"
                elif rol == "lista_revistas":
                    query_cypher = "MATCH (r:Revista) RETURN r.titulo AS n, '' AS ap ORDER BY n LIMIT 100"
                    titulo = "Aquí tienes las **revistas literarias y publicaciones** que tengo registradas (mostrando hasta 100):\n"
                elif rol == "lista_agrupaciones":
                    query_cypher = "MATCH (ag:Agrupacion) RETURN ag.nombre AS n, '' AS ap ORDER BY n LIMIT 100"
                    titulo = "Estas son las **agrupaciones y movimientos literarios** en mi base de datos (mostrando hasta 100):\n"
                elif rol == "lista_antologias":
                    query_cypher = "MATCH (an:Antologia) RETURN an.titulo AS n, '' AS ap ORDER BY n LIMIT 100"
                    titulo = "¡Claro! Aquí están las **antologías** registradas (mostrando hasta 100):\n"
                
                nombres = []
                try:
                    for rec in session.run(query_cypher):
                        n = rec["n"] or ""
                        ap = rec["ap"] or ""
                        nombre = f"{n} {ap}".strip()
                        if nombre and nombre.lower() not in {"desconocido desconocido", "desconocido"}:
                            nombres.append(nombre)
                except Exception as e:
                    logger.warning(f"Error en consulta de catálogo: {e}")
                
                if nombres:
                    respuesta = titulo
                    # Eliminar duplicados manteniendo el orden
                    nombres_unicos = list(dict.fromkeys(nombres))
                    for nombre in nombres_unicos:
                        respuesta += f"- **{nombre}**\n"
                else:
                    respuesta = "Aún no hay registros de este tipo en la base de datos."
                
                return {
                    "respuesta_texto": respuesta,
                    "metadata": None,
                    "relatedQuestions": [],
                    "fuentes": [],
                    "imagenes_relacionadas": [],
                }
            # --- FIN INTERCEPTAR ---
            
            intent = detectar_intencion(search_query)
            print(f"-> Paso 0: Rol={rol} / intención RRF={intent}")
            print("-> Paso 1: Buscando coincidencias exactas (Full-Text)...")
            resultados_ft = self._buscar_fulltext(session, search_query, limit=5)
            print("-> Paso 2: Generando Embedding y buscando similitudes (Vectorial)...")
            resultados_vec = self._buscar_vectorial(session, search_query, limit=5)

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
                        "¿Quién fue Jean Aristeguieta?",
                        "¿Qué fue el Grupo Literario Guayana?",
                        "¿Cuál es la leyenda de La Serpiente de Siete Cabezas?",
                    ],
                    "fuentes": [],
                    "imagenes_relacionadas": [],
                }

            # 2c. Resolver entidad principal con evidencia
            primaria = resolver_entidad_primaria(session, query, unicos, rol=rol)
            if primaria and primaria.get("confidence", 0) < 0.35 and rol in {
                "identidad_autor", "atribucion_obra", "obras_de_autor", "mito"
            }:
                # Baja confianza: no forzar tarjeta ajena; seguir con contexto mínimo
                print(f"-> Entidad primaria con baja confianza ({primaria.get('confidence'):.2f})")

            print(
                f"-> Entidad primaria: {primaria.get('tipo') if primaria else None} "
                f"fid={primaria.get('fichaId') if primaria else None} "
                f"conf={primaria.get('confidence') if primaria else None}"
            )

            # 3–4. Enriquecer: estricto (1 entidad) vs multi (temático/general)
            print("-> Paso 3: Enriqueciendo la información encontrada...")
            enrich_n = max(1, Config.SEARCH_ENRICH_TOP_N)
            conf_prim = float((primaria or {}).get("confidence") or 0)
            # Temático/general: varias obras/chunks (comportamiento pre-acotación).
            # Roles estrictos con confianza alta: una entidad + vecinos conectados.
            modo_multi = (
                rol in {ROL_TEMATICO, ROL_GENERAL}
                or rol not in ROLES_ESTRICTOS
                or (rol in ROLES_ESTRICTOS and conf_prim < 0.35 and rol != "contenido_documental")
            )
            if rol == "contenido_documental":
                modo_multi = False

            datos_enriquecidos: Dict[str, Any] = {}
            chunks_ctx: List[Dict] = []
            ficha_conectados: set = set()
            ficha_mencionados: set = set()

            if modo_multi:
                print(f"-> Modo multi-entidad (rol={rol}): enriquecer top obras/chunks")
                enrich_multi = max(enrich_n + 3, 6) if rol == ROL_TEMATICO else max(enrich_n, 4)
                datos_enriquecidos = {
                    "modo_tematico": rol == ROL_TEMATICO,
                    "modo_multi": True,
                    "obras": [],
                    "antologias": [],
                    "mitos": [],
                    "chunks": [],
                }
                tipo_prio = {"Chunk": 0, "Obra": 1, "Antologia": 2, "MitoLeyenda": 3, "Autor": 4}
                candidatos = sorted(
                    unicos[: max(enrich_multi + 2, 8)],
                    key=lambda r: (
                        tipo_prio.get(r.get("tipo") or "", 9),
                        -float(r.get("score") or 0),
                    ),
                )[:enrich_multi]

                obras_acc: List[Dict] = []
                autores_vistos: set = set()
                for cand in candidatos:
                    tipo_c = cand.get("tipo") or ""
                    nodo = cand.get("nodo") or {}
                    fid = nodo.get("fichaId")
                    if tipo_c == "Chunk":
                        enc = self._enriquecer_chunk(session, nodo)
                        chunks_ctx.append(enc)
                        ent = enc.get("entidad")
                        if ent and ent.get("fichaId"):
                            if not any(o.get("fichaId") == ent["fichaId"] for o in obras_acc):
                                try:
                                    lab = session.run(
                                        "MATCH (n {fichaId: $fid}) RETURN labels(n) AS labels LIMIT 1",
                                        fid=ent["fichaId"],
                                    ).single()
                                    labels = list(lab["labels"]) if lab else []
                                except Exception:
                                    labels = []
                                if "Obra" in labels:
                                    obra_n = (
                                        ent
                                        if ent.get("titulo")
                                        else (enriquecer_obra(session, ent).get("obra") or ent)
                                    )
                                    obras_acc.append(obra_n)
                                    ficha_conectados.add(ent["fichaId"])
                        continue
                    if tipo_c == "Obra":
                        parcial = enriquecer_obra(session, nodo)
                        obra_n = dict(parcial.get("obra") or nodo)
                        if parcial.get("autor"):
                            a = parcial["autor"]
                            obra_n["autor_nombre"] = (
                                a.get("nombre_completo")
                                or f"{a.get('nombres', '')} {a.get('apellidos', '')}".strip()
                            )
                        if obra_n.get("fichaId") and not any(
                            o.get("fichaId") == obra_n["fichaId"] for o in obras_acc
                        ):
                            obras_acc.append(obra_n)
                            ficha_conectados.add(obra_n["fichaId"])
                        if parcial.get("autor") and parcial["autor"].get("fichaId"):
                            afid = parcial["autor"]["fichaId"]
                            if afid not in autores_vistos:
                                autores_vistos.add(afid)
                                # En temático no fijar un autor global (sesga la lista)
                                if rol != ROL_TEMATICO and not datos_enriquecidos.get("autor"):
                                    datos_enriquecidos["autor"] = parcial["autor"]
                                    datos_enriquecidos["relacion_autor"] = parcial.get(
                                        "relacion_autor"
                                    )
                                ficha_conectados.add(afid)
                        continue
                    if tipo_c == "Antologia":
                        parcial = enriquecer_antologia(session, nodo)
                        an = parcial.get("antologia") or nodo
                        if an.get("fichaId") and not any(
                            x.get("fichaId") == an["fichaId"]
                            for x in datos_enriquecidos["antologias"]
                        ):
                            datos_enriquecidos["antologias"].append(an)
                            ficha_conectados.add(an["fichaId"])
                        continue
                    if tipo_c == "MitoLeyenda":
                        parcial = enriquecer_mito(session, nodo)
                        m = parcial.get("mito") or nodo
                        if m.get("fichaId") and not any(
                            x.get("fichaId") == m["fichaId"] for x in datos_enriquecidos["mitos"]
                        ):
                            datos_enriquecidos["mitos"].append(m)
                            ficha_conectados.add(m["fichaId"])
                        continue
                    if tipo_c == "Autor" and fid:
                        parcial = enriquecer_autor(session, nodo)
                        for o in (parcial.get("obras") or [])[:4]:
                            if o.get("fichaId") and not any(
                                x.get("fichaId") == o["fichaId"] for x in obras_acc
                            ):
                                obras_acc.append(o)
                                ficha_conectados.add(o["fichaId"])
                        ficha_conectados.add(fid)

                datos_enriquecidos["obras"] = obras_acc[:8]
                datos_enriquecidos.pop("obra", None)
                datos_enriquecidos["entidad_primaria_tipo"] = (
                    "Tematico" if rol == ROL_TEMATICO else "Multi"
                )
                datos_enriquecidos["entidad_primaria_etiqueta"] = (
                    "varias obras / evidencias del tema"
                    if rol == ROL_TEMATICO
                    else "varias entidades relacionadas"
                )
            elif primaria and primaria.get("tipo") not in {
                None,
                "Chunk",
                "DocumentoPDF",
                "Multimedia",
            }:
                datos_enriquecidos = self._enriquecer_por_tipo(
                    session, primaria["tipo"], primaria["nodo"]
                )
                if primaria.get("autor_relacionado"):
                    datos_enriquecidos["autor"] = primaria["autor_relacionado"]
                    if primaria["tipo"] in {"Obra", "Antologia"}:
                        datos_enriquecidos["autor_probado"] = True
                        if not datos_enriquecidos.get("relacion_autor"):
                            datos_enriquecidos["relacion_autor"] = (
                                "COMPILO"
                                if primaria["tipo"] == "Antologia"
                                else "ESCRIBIO"
                            )
                datos_enriquecidos["entidad_primaria_tipo"] = primaria["tipo"]
                datos_enriquecidos["entidad_primaria_etiqueta"] = etiqueta_nodo(
                    primaria["tipo"], primaria.get("nodo") or {}
                )
            elif primaria and primaria.get("tipo") == "Chunk":
                enc = self._enriquecer_chunk(session, primaria["nodo"])
                chunks_ctx.append(enc)
                datos_enriquecidos = {"chunks": [enc], "documento": enc.get("documento")}
                if enc.get("entidad"):
                    entidad = enc["entidad"]
                    labels = []
                    try:
                        lab = session.run(
                            "MATCH (n {fichaId: $fid}) RETURN labels(n) AS labels LIMIT 1",
                            fid=entidad.get("fichaId"),
                        ).single()
                        labels = list(lab["labels"]) if lab else []
                    except Exception:
                        labels = []
                    for label in ("Obra", "Autor", "MitoLeyenda", "Antologia", "Revista"):
                        if label in labels:
                            base = self._enriquecer_por_tipo(session, label, entidad)
                            base["chunks"] = [enc]
                            base["entidad_primaria_tipo"] = label
                            base["entidad_primaria_etiqueta"] = etiqueta_nodo(label, entidad)
                            datos_enriquecidos = base
                            primaria = {
                                **primaria,
                                "tipo": label,
                                "nodo": entidad,
                                "fichaId": entidad.get("fichaId"),
                            }
                            break
                else:
                    datos_enriquecidos["entidad_primaria_tipo"] = "Chunk"
            else:
                top = unicos[0]
                datos_enriquecidos = self._enriquecer_por_tipo(
                    session, top["tipo"], top["nodo"]
                )
                datos_enriquecidos["entidad_primaria_tipo"] = top["tipo"]
                datos_enriquecidos["entidad_primaria_etiqueta"] = etiqueta_nodo(
                    top["tipo"], top.get("nodo") or {}
                )

            if primaria:
                ficha_conectados |= set(primaria.get("evidence_ids") or [])
            if datos_enriquecidos.get("autor") and datos_enriquecidos["autor"].get("fichaId"):
                ficha_conectados.add(datos_enriquecidos["autor"]["fichaId"])
            if datos_enriquecidos.get("obra") and datos_enriquecidos["obra"].get("fichaId"):
                ficha_conectados.add(datos_enriquecidos["obra"]["fichaId"])
            for o in datos_enriquecidos.get("obras") or []:
                if o.get("fichaId"):
                    ficha_conectados.add(o["fichaId"])
            for an in datos_enriquecidos.get("antologias") or []:
                if an.get("fichaId"):
                    ficha_conectados.add(an["fichaId"])
            for m in datos_enriquecidos.get("mitos") or []:
                if m.get("fichaId"):
                    ficha_conectados.add(m["fichaId"])

            for r in unicos[: enrich_n + 3]:
                nodo = r.get("nodo") or {}
                tipo = r.get("tipo") or ""
                etiq = etiqueta_nodo(tipo, nodo)
                fid = nodo.get("fichaId")
                if fid and etiq and contiene_mencion(query, etiq, min_token_overlap=0.5):
                    ficha_mencionados.add(fid)

            if not modo_multi:
                secundarios: List[Dict[str, Any]] = []
                candidatos = unicos[:enrich_n]
                if intent == "contenido":
                    candidatos = sorted(
                        unicos[: max(enrich_n + 3, 6)],
                        key=lambda r: (
                            0
                            if r["tipo"] == "Chunk"
                            else (1 if r["tipo"] == "Obra" else 2)
                        ),
                    )[:enrich_n]

                primaria_fid = (primaria or {}).get("fichaId")
                for cand in candidatos:
                    nodo = cand.get("nodo") or {}
                    fid = nodo.get("fichaId") or nodo.get("chunk_id")
                    if primaria_fid and fid == primaria_fid:
                        continue
                    if cand["tipo"] == "Chunk":
                        enc = self._enriquecer_chunk(session, cand["nodo"])
                        chunks_ctx.append(enc)
                        continue
                    if intent == "contenido" and cand["tipo"] == "Obra":
                        parcial = enriquecer_obra(session, cand["nodo"])
                    else:
                        if fid and fid not in ficha_conectados and fid not in ficha_mencionados:
                            continue
                        parcial = self._enriquecer_por_tipo(
                            session, cand["tipo"], cand["nodo"]
                        )
                    secundarios.append(parcial)

                if secundarios:
                    datos_enriquecidos = merge_enriquecimiento_acotado(
                        datos_enriquecidos,
                        secundarios,
                        ficha_ids_mencionados=ficha_mencionados,
                        ficha_ids_conectados=ficha_conectados,
                    )

            extras = [r for r in unicos if r["tipo"] == "Chunk"]
            # En modo multi/temático no acotar chunks a un solo libro
            docs_ancla: set = set()
            if not modo_multi:
                docs_ancla = set(docs or [])
                if datos_enriquecidos.get("obra") and datos_enriquecidos["obra"].get("fichaId"):
                    try:
                        for row in session.run(
                            """
                            MATCH (d:DocumentoPDF)-[:REFERENCIA_A]->(o:Obra {fichaId: $fid})
                            RETURN d.doc_id AS doc_id
                            """,
                            fid=datos_enriquecidos["obra"]["fichaId"],
                        ):
                            if row["doc_id"]:
                                docs_ancla.add(row["doc_id"])
                    except Exception:
                        pass
            for r in extras:
                if docs_ancla:
                    if (r.get("nodo") or {}).get("doc_id") not in docs_ancla:
                        continue
                enc = self._enriquecer_chunk(session, r["nodo"])
                cid = (enc.get("chunk") or {}).get("chunk_id") or enc.get("texto", "")[:40]
                if not any(
                    ((x.get("chunk") or {}).get("chunk_id") == cid) or (x is enc)
                    for x in chunks_ctx
                ):
                    chunks_ctx.append(enc)
            if chunks_ctx:
                lim_chunks = 8 if modo_multi else 6
                datos_enriquecidos["chunks"] = chunks_ctx[:lim_chunks]

            # Metadata: no tarjeta de un solo autor en preguntas temáticas/listas
            metadata = None
            conf = (primaria or {}).get("confidence") or 0
            if datos_enriquecidos.get("modo_tematico") or datos_enriquecidos.get("modo_multi"):
                metadata = None
            elif (primaria or {}).get("tipo") == "MitoLeyenda":
                metadata = None
            elif intent == "contenido" and chunks_ctx and not datos_enriquecidos.get("autor_probado"):
                if datos_enriquecidos.get("autor") and datos_enriquecidos.get("obra"):
                    metadata = construir_metadata_autor(datos_enriquecidos)
            elif conf >= 0.35 or datos_enriquecidos.get("autor_probado"):
                metadata = construir_metadata_autor(datos_enriquecidos)
            elif datos_enriquecidos.get("autor") and (primaria or {}).get("tipo") == "Autor":
                metadata = construir_metadata_autor(datos_enriquecidos)

            # 5. Formatear contexto y sintetizar respuesta
            contexto = formatear_contexto(datos_enriquecidos)
            print("-> Paso 4: Redactando respuesta con Inteligencia Artificial (por favor espera)...")
            # Historial: conservar en temático/general; anular en roles de atribución/identidad
            hist_para_llm = history
            if intent in {"contenido", "mito"} or rol in {
                "atribucion_obra",
                "obras_de_autor",
                "mito",
                "identidad_autor",
                "contenido_documental",
            }:
                hist_para_llm = None
            respuesta_texto = self._sintetizar_respuesta(query, contexto, hist_para_llm)
            respuesta_texto = normalizar_respuesta_listas(respuesta_texto)

            # 6. Generar preguntas relacionadas, fuentes e imágenes
            preguntas = self._generar_preguntas_relacionadas(datos_enriquecidos)
            fids_fuentes, docs_fuentes = _recolectar_ids_fuentes_permitidos(
                None if modo_multi else primaria,
                datos_enriquecidos,
                ficha_conectados=ficha_conectados,
                ficha_mencionados=ficha_mencionados,
            )
            docs_fuentes |= docs_ancla
            # Temático: si aún no hay fids, usar top resultados literarios
            if modo_multi and not fids_fuentes:
                for r in unicos[:8]:
                    n = r.get("nodo") or {}
                    if n.get("fichaId") and r.get("tipo") in {
                        "Obra",
                        "Autor",
                        "Antologia",
                        "MitoLeyenda",
                    }:
                        fids_fuentes.add(n["fichaId"])
            resultados_fuentes = filtrar_resultados_para_fuentes(
                unicos,
                ficha_ids_permitidos=fids_fuentes if fids_fuentes else None,
                doc_ids_permitidos=docs_fuentes if docs_fuentes else None,
                max_n=8,
            )
            fuentes = self._construir_fuentes(resultados_fuentes)

            from src.busqueda.imagenes_relacionadas import recolectar_imagenes_relacionadas

            if modo_multi:
                # Permitir imágenes de todas las obras/mitos enriquecidos
                permitidas = []
                for o in datos_enriquecidos.get("obras") or []:
                    permitidas.append(("Obra", o))
                for an in datos_enriquecidos.get("antologias") or []:
                    permitidas.append(("Antologia", an))
                for m in datos_enriquecidos.get("mitos") or []:
                    permitidas.append(("MitoLeyenda", m))
                if datos_enriquecidos.get("autor"):
                    permitidas.append(("Autor", datos_enriquecidos["autor"]))
                if not permitidas:
                    permitidas = None
            elif primaria:
                permitidas = entidades_permitidas_para_imagenes(primaria, datos_enriquecidos)
            else:
                permitidas = None
            imagenes_relacionadas = recolectar_imagenes_relacionadas(
                session,
                datos_enriquecidos,
                entidades_permitidas=permitidas,
            )

            print("-> Paso 5: ¡Proceso finalizado! Enviando resultados al cliente.")

            return {
                "respuesta_texto": respuesta_texto,
                "metadata": metadata,
                "relatedQuestions": preguntas,
                "fuentes": fuentes,
                "imagenes_relacionadas": imagenes_relacionadas,
                "ranking_debug": {
                    "intent": intent,
                    "rol": rol,
                    "entidad_primaria": {
                        "tipo": (primaria or {}).get("tipo"),
                        "fichaId": (primaria or {}).get("fichaId"),
                        "confidence": (primaria or {}).get("confidence"),
                    },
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
            if datos_obra.get("autor"):
                base = enriquecer_autor(session, datos_obra["autor"])
                # Conservar obra + multimedia de la obra (no descartar al enriquecer autor)
                base["obra"] = datos_obra.get("obra") or nodo
                base["relacion_autor"] = datos_obra.get("relacion_autor")
                base["autor_probado"] = True
                # Para atribución: no volcar bibliografía completa si no es pregunta de obras
                obras = list(base.get("obras") or [])
                if not any(o.get("fichaId") == nodo.get("fichaId") for o in obras):
                    obras.insert(0, nodo)
                base["obras"] = obras
                media = list(base.get("multimedia") or [])
                for m in datos_obra.get("multimedia") or []:
                    mid = m.get("fichaId") or m.get("enlace")
                    if mid and not any(
                        (x.get("fichaId") or x.get("enlace")) == mid for x in media
                    ):
                        media.append(m)
                # Preferir multimedia de la obra; limitar multimedia del autor a retratos
                base["multimedia"] = list(datos_obra.get("multimedia") or []) + [
                    m for m in media
                    if (m.get("tipo") or "").lower() == "imagen"
                    and m not in (datos_obra.get("multimedia") or [])
                ][:2]
                return base
            return {
                "obra": nodo,
                "obras": [nodo],
                "multimedia": datos_obra.get("multimedia") or [],
                "relacion_autor": datos_obra.get("relacion_autor"),
            }

        elif tipo == "Critica":
            return self._enriquecer_desde_critica(session, nodo)

        elif tipo == "Agrupacion":
            return {"agrupaciones": [nodo]}

        elif tipo == "MitoLeyenda":
            return enriquecer_mito(session, nodo)

        elif tipo == "Revista":
            return {"revistas": [nodo]}

        elif tipo == "Antologia":
            return enriquecer_antologia(session, nodo)

        elif tipo == "Multimedia":
            return self._enriquecer_desde_multimedia(session, nodo)

        elif tipo == "Chunk":
            enriquecido = self._enriquecer_chunk(session, nodo)
            # Preferir entidad literaria si el documento está vinculado
            entidad = enriquecido.get("entidad")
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
                if "Autor" in labels:
                    base = enriquecer_autor(session, entidad)
                    base["chunks"] = [enriquecido]
                    return base
            return {"chunks": [enriquecido], "documento": enriquecido.get("documento")}

        elif tipo == "DocumentoPDF":
            return {"documento": nodo}

        else:
            # Revista, Antologia, etc.
            return {tipo.lower(): [nodo]}

    def _enriquecer_desde_critica(self, session, nodo_critica: dict) -> dict:
        """Busca el autor relacionado a la crítica y enriquece desde él."""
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
                return enriquecer_autor(session, autor_nodo)
        except Exception as e:
            logger.warning("Error al enriquecer desde crítica: %s", e)

        return {"criticas": [nodo_critica]}

    def _enriquecer_desde_multimedia(self, session, nodo_multimedia: dict) -> dict:
        """Busca la entidad relacionada al nodo multimedia y enriquece desde ahí."""
        try:
            records = session.run(
                """
                MATCH (m:Multimedia {fichaId: $fichaId})-[:ASOCIADA_A]->(e)
                RETURN e, labels(e) AS labels
                LIMIT 1
                """,
                fichaId=nodo_multimedia.get("fichaId"),
            )
            record = records.single()
            if record and record["e"]:
                entidad = dict(record["e"])
                entidad.pop("embedding", None)
                labels = list(record["labels"] or [])
                for label in (
                    "Autor",
                    "Obra",
                    "Revista",
                    "Antologia",
                    "MitoLeyenda",
                ):
                    if label in labels:
                        base = self._enriquecer_por_tipo(session, label, entidad)
                        # Asegurar que la multimedia que disparó la búsqueda esté presente
                        media = list(base.get("multimedia") or [])
                        mid = nodo_multimedia.get("fichaId") or nodo_multimedia.get("enlace")
                        if mid and not any(
                            (x.get("fichaId") or x.get("enlace")) == mid for x in media
                        ):
                            media.insert(0, nodo_multimedia)
                        base["multimedia"] = media
                        return base
        except Exception as e:
            logger.warning("Error al enriquecer desde multimedia: %s", e)

        return {"multimedia": [nodo_multimedia]}
