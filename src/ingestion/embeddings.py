"""
Generación centralizada de embeddings (Ollama nomic-embed-text, 768 dims).

Contrato PRO-32:
- Prefijos nomic: search_document: / search_query:
- Validación de dimensión y valores finitos
- Textos semánticos consistentes (incluye nombre del autor; multimedia sin URL sola)
- Batch para críticas, obras, chunks y entidades auxiliares
"""

from __future__ import annotations

import logging
import math
from typing import List, Optional, Sequence

from langchain_ollama import OllamaEmbeddings

from src.config import Config
from src.ingestion.schemas import (
    AgrupacionSchema,
    AntologiaSchema,
    AutorSchema,
    CriticaSchema,
    FichaLiterariaSchema,
    MitoLeyendaSchema,
    Multimedia,
    ObraSchema,
    RevistaSchema,
)

logger = logging.getLogger(__name__)

_embeddings_client: Optional[OllamaEmbeddings] = None


def get_embeddings_client() -> OllamaEmbeddings:
    global _embeddings_client
    if _embeddings_client is None:
        modelo = Config.OLLAMA_EMBEDDING_MODEL
        _embeddings_client = OllamaEmbeddings(
            model=modelo,
            base_url=Config.OLLAMA_BASE_URL,
        )
        logger.info(
            "OllamaEmbeddings inicializado: %s en %s (dim=%s, ver=%s)",
            modelo,
            Config.OLLAMA_BASE_URL,
            Config.EMBEDDING_DIMENSION,
            Config.EMBEDDING_VERSION,
        )
    return _embeddings_client


def validate_embedding(vector: Optional[Sequence[float]]) -> Optional[List[float]]:
    """Acepta solo vectores de la dimensión esperada con valores finitos."""
    if vector is None:
        return None
    expected = Config.EMBEDDING_DIMENSION
    if len(vector) != expected:
        logger.warning("Embedding con dimensión %s (esperada %s)", len(vector), expected)
        return None
    out: List[float] = []
    for v in vector:
        try:
            fv = float(v)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(fv):
            return None
        out.append(fv)
    return out


def embedding_meta() -> dict:
    return {
        "embedding_model": Config.OLLAMA_EMBEDDING_MODEL,
        "embedding_dimension": Config.EMBEDDING_DIMENSION,
        "embedding_version": Config.EMBEDDING_VERSION,
    }


def generar_embedding(texto: str, *, as_query: bool = False) -> Optional[List[float]]:
    if not texto or not texto.strip():
        return None
    prefix = Config.EMBEDDING_PREFIX_QUERY if as_query else Config.EMBEDDING_PREFIX_DOCUMENT
    try:
        cliente = get_embeddings_client()
        raw = cliente.embed_query(f"{prefix}{texto.strip()}")
        return validate_embedding(raw)
    except Exception as e:
        logger.warning("No se pudo generar embedding: %s", e)
        print(f"⚠️  No se pudo generar embedding: {e}")
        return None


def generar_embeddings_batch(
    textos: List[str],
    *,
    as_query: bool = False,
) -> List[Optional[List[float]]]:
    if not textos:
        return []

    prefix = Config.EMBEDDING_PREFIX_QUERY if as_query else Config.EMBEDDING_PREFIX_DOCUMENT
    indices_validos = [(i, t) for i, t in enumerate(textos) if t and t.strip()]
    resultado: List[Optional[List[float]]] = [None] * len(textos)
    if not indices_validos:
        return resultado

    try:
        cliente = get_embeddings_client()
        textos_validos = [f"{prefix}{t.strip()}" for _, t in indices_validos]
        vectores = cliente.embed_documents(textos_validos)
        for (i, _), vector in zip(indices_validos, vectores):
            resultado[i] = validate_embedding(vector)
    except Exception as e:
        logger.warning("Error en embed_documents batch: %s", e)
        print(f"⚠️  Error en generación de embeddings en lote: {e}")

    return resultado


# ---------------------------------------------------------------------------
# Constructores de texto semántico
# ---------------------------------------------------------------------------

def texto_autor(autor: AutorSchema) -> str:
    nombre = autor.nombre_completo or f"{autor.nombres} {autor.apellidos}".strip()
    partes = [
        nombre,
        f"Seudónimo: {autor.seudonimo}" if autor.seudonimo else "",
        autor.tematica_principal or "",
        autor.actividad_relevante or "",
        autor.contexto_vivio or "",
        f"Género: {autor.genero_principal}" if autor.genero_principal else "",
    ]
    return " ".join(p for p in partes if p).strip()


def texto_obra(obra: ObraSchema) -> str:
    partes = [
        obra.titulo,
        obra.genero or "",
        obra.descripcion or "",
        f"Editorial: {obra.editorial}" if obra.editorial else "",
        (obra.texto_completo or "")[:800],
    ]
    return " ".join(p for p in partes if p).strip()


def texto_critica(critica: CriticaSchema) -> str:
    partes = [
        critica.titulo,
        f"de {critica.autor}" if critica.autor else "",
        critica.descripcion_resumen or "",
        critica.tipo or "",
    ]
    return " ".join(p for p in partes if p).strip()


def texto_multimedia(media: Multimedia) -> str:
    """Texto semántico: nombre/tipo/restricción. Nunca solo URL."""
    nombre = getattr(media, "nombre", None) or ""
    # Inferir nombre desde enlace si parece archivo local
    enlace = media.enlace or ""
    if not nombre and enlace:
        # Usar basename solo como etiqueta, no la URL completa
        nombre = enlace.rstrip("/").split("/")[-1]
        if nombre.startswith("api") or len(nombre) > 80:
            nombre = ""
    partes = [
        media.tipo or "recurso",
        nombre,
        f"acceso {media.restriccion}" if media.restriccion else "",
        f"doc {media.doc_id}" if media.doc_id else "",
    ]
    return " ".join(p for p in partes if p).strip()


def texto_mito(mito: MitoLeyendaSchema) -> str:
    partes = [
        mito.titulo,
        mito.comunidad_creadora or "",
        mito.tema_principal or "",
        mito.descripcion or "",
        (mito.texto_completo or "")[:800],
    ]
    return " ".join(p for p in partes if p).strip()


def texto_revista(revista: RevistaSchema) -> str:
    partes = [
        revista.titulo,
        revista.descripcion or "",
        revista.secciones or "",
        revista.text or "",
        (revista.texto_completo or "")[:800],
    ]
    return " ".join(p for p in partes if p).strip()


def texto_antologia(antologia: AntologiaSchema) -> str:
    partes = [antologia.titulo, antologia.genero or "", antologia.descripcion or ""]
    return " ".join(p for p in partes if p).strip()


def texto_agrupacion(ag: AgrupacionSchema) -> str:
    partes = [ag.nombre, ag.caracteristica_general or "", ag.actividades or ""]
    return " ".join(p for p in partes if p).strip()


# Aliases internos usados por poblar_embeddings
_texto_autor_from_ficha = None  # placeholder; usar texto_autor


def poblar_embeddings(ficha: FichaLiterariaSchema) -> FichaLiterariaSchema:
    print("🧮 Generando embeddings (PRO-32 / nomic prefijado)...")
    meta = embedding_meta()
    autor = ficha.autor

    if autor is not None and autor.criticas:
        vectores = generar_embeddings_batch([texto_critica(c) for c in autor.criticas])
        for critica, vector in zip(autor.criticas, vectores):
            critica.embedding = vector

    if autor is not None:
        autor.embedding = generar_embedding(texto_autor(autor))
        for media in autor.multimedia:
            media.embedding = generar_embedding(texto_multimedia(media))

        if autor.obras:
            vectores = generar_embeddings_batch([texto_obra(o) for o in autor.obras])
            for obra, vector in zip(autor.obras, vectores):
                obra.embedding = vector
                for media in obra.multimedia:
                    media.embedding = generar_embedding(texto_multimedia(media))

    # Agrupaciones / revistas / antologías / mitos
    if ficha.agrupaciones:
        vectores = generar_embeddings_batch([texto_agrupacion(a) for a in ficha.agrupaciones])
        for ag, vector in zip(ficha.agrupaciones, vectores):
            setattr(ag, "embedding", vector)

    for revista in ficha.revistas:
        setattr(revista, "embedding", generar_embedding(texto_revista(revista)))
        for media in revista.multimedia:
            media.embedding = generar_embedding(texto_multimedia(media))

    for antologia in ficha.antologias:
        setattr(antologia, "embedding", generar_embedding(texto_antologia(antologia)))
        for media in antologia.multimedia:
            media.embedding = generar_embedding(texto_multimedia(media))

    if ficha.mitos_leyendas:
        vectores = generar_embeddings_batch([texto_mito(m) for m in ficha.mitos_leyendas])
        for mito, vector in zip(ficha.mitos_leyendas, vectores):
            setattr(mito, "embedding", vector)
            for media in mito.multimedia:
                media.embedding = generar_embedding(texto_multimedia(media))

    if ficha.chunks:
        textos = [c.texto for c in ficha.chunks]
        # Batch por EMBEDDING_BATCH_SIZE
        batch_size = max(1, Config.EMBEDDING_BATCH_SIZE)
        all_vecs: List[Optional[List[float]]] = []
        for i in range(0, len(textos), batch_size):
            all_vecs.extend(generar_embeddings_batch(textos[i : i + batch_size]))
        for chunk, vector in zip(ficha.chunks, all_vecs):
            chunk.embedding = vector

    # Adjuntar meta en nodos que lo soporten vía atributos dinámicos
    for obj in [autor] if autor else []:
        for k, v in meta.items():
            setattr(obj, k, v)

    print("✅ Embeddings generados (batch + validación de dimensión).")
    return ficha


# Compat helpers for older imports
def _texto_critica(critica: CriticaSchema) -> str:
    return texto_critica(critica)


def _texto_autor(ficha: FichaLiterariaSchema) -> str:
    if ficha.autor is None:
        return ""
    return texto_autor(ficha.autor)
