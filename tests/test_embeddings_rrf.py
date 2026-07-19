"""Unitarias PRO-32: textos de embedding, validación, RRF e IDs multimedia."""

from __future__ import annotations

from src.busqueda.buscador import detectar_intencion, fusionar_rrf
from src.config import Config
from src.database.insertor import multimedia_ficha_id, generar_id
from src.ingestion.embeddings import (
    texto_autor,
    texto_critica,
    texto_multimedia,
    texto_obra,
    validate_embedding,
)
from src.ingestion.schemas import AutorSchema, CriticaSchema, Multimedia, ObraSchema


def test_validate_embedding_dimension():
    good = [0.1] * Config.EMBEDDING_DIMENSION
    assert validate_embedding(good) is not None
    assert validate_embedding([0.1] * 10) is None
    assert validate_embedding(None) is None


def test_texto_autor_incluye_nombre():
    autor = AutorSchema(
        nombres="Ramón",
        apellidos="Montes",
        sexo="Masculino",
        genero_principal="Poesía",
        tematica_principal="Orinoco",
        actividad_relevante="Poeta guayanés",
    )
    t = texto_autor(autor)
    assert "Ramón" in t or "Montes" in t
    assert "Orinoco" in t


def test_texto_obra_y_critica():
    obra = ObraSchema(
        titulo="Versos del Caroní",
        genero="Poesía",
        fecha_publicacion="1980",
        descripcion="Paisaje fluvial",
    )
    assert "Versos" in texto_obra(obra)
    critica = CriticaSchema(
        tipo="artículo",
        autor="Pérez",
        titulo="Sobre Montes",
        fecha_publicacion="1990",
        referencia_bibliografica="Rev. X",
        descripcion_resumen="Análisis",
    )
    tc = texto_critica(critica)
    assert "Pérez" in tc
    assert "Sobre Montes" in tc


def test_texto_multimedia_no_es_url_sola():
    m = Multimedia(
        enlace="https://example.com/very/long/path/file.pdf",
        tipo="pdf",
        nombre="libro.pdf",
        restriccion="privado",
        doc_id="PDF_abc",
    )
    t = texto_multimedia(m)
    assert "pdf" in t.lower()
    assert "libro.pdf" in t
    assert "https://example.com" not in t


def test_multimedia_ficha_id_canonical():
    m = Multimedia(enlace="/tmp/x.pdf", tipo="pdf", doc_id="PDF_deadbeef")
    assert multimedia_ficha_id(m) == "MEDIA_PDF_deadbeef"
    m2 = Multimedia(enlace="http://a/b/c.jpg", tipo="imagen")
    assert multimedia_ficha_id(m2).startswith("MULTIMEDIA_")


def test_generar_id_determinista():
    a = generar_id("AUTOR", "Juan_Perez")
    b = generar_id("AUTOR", "Juan_Perez")
    assert a == b


def test_detectar_intencion():
    assert detectar_intencion("¿Quién es el protagonista del libro?") == "contenido"
    assert detectar_intencion("¿Quién es Ramón Montes?") == "identidad"
    assert detectar_intencion("¿Qué obras publicó en 1980?") == "obra"


def test_fusionar_rrf_prioriza_contenido():
    ft = [
        {"tipo": "Autor", "score": 12.0, "nodo": {"fichaId": "A1", "nombres": "X"}},
        {"tipo": "Chunk", "score": 3.0, "nodo": {"chunk_id": "C1", "doc_id": "D1", "texto": "hola"}},
    ]
    vec = [
        {"tipo": "Chunk", "score": 0.9, "nodo": {"chunk_id": "C1", "doc_id": "D1", "texto": "hola"}},
        {"tipo": "Obra", "score": 0.7, "nodo": {"fichaId": "O1", "titulo": "Y"}},
    ]
    fused = fusionar_rrf([ft, vec], intent="contenido", top_k=5)
    assert fused
    # Con intención contenido, Chunk debe rankear alto
    types = [r["tipo"] for r in fused[:2]]
    assert "Chunk" in types
