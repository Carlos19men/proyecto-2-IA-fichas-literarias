"""Tests: libros enteros vía chunks ligados a Obra/Revista/Mito."""

from src.database.insertor import (
    _texto_completo_corto,
    generar_id,
)
from src.ingestion.chunk_destino import (
    anotar_chunks_con_destino,
    resolver_padre_chunk,
)
from src.ingestion.chunking import chunk_text
from src.ingestion.schemas import (
    AutorSchema,
    ChunkSchema,
    FichaLiterariaSchema,
    MitoLeyendaSchema,
    Multimedia,
    ObraSchema,
    RevistaSchema,
)


def test_chunk_text_divide_libro_largo():
    texto = ("Capítulo uno. " * 200) + ("Capítulo dos. " * 200)
    chunks = chunk_text(texto, "novela_larga.docx")
    assert len(chunks) >= 2
    assert all(c["source_file"] == "novela_larga.docx" for c in chunks)
    assert sum(len(c["texto"]) for c in chunks) >= len(texto) * 0.9


def test_anotar_chunks_desde_multimedia_obra():
    chunks = [
        {
            "chunk_id": "libro_chunk_0001",
            "source_file": "Los_piratas.pdf",
            "order": 1,
            "texto": "Había una vez…",
            "metadata": {},
            "doc_id": "PDF_abc",
        }
    ]
    anotar_chunks_con_destino(
        chunks,
        multimedia_items=[
            {
                "nombre": "Los_piratas.pdf",
                "doc_id": "PDF_abc",
                "destino": "obra",
                "titulo_destino": "Los piratas",
            }
        ],
    )
    assert chunks[0]["metadata"]["destino"] == "obra"
    assert chunks[0]["metadata"]["titulo_destino"] == "Los piratas"


def test_anotar_chunks_desde_ficha_tras_adjuntar():
    obra = ObraSchema(
        titulo="Cantos de Upata",
        genero="Poesía",
        fecha_publicacion="1950",
        multimedia=[
            Multimedia(
                enlace="/api/documentos/PDF_1/archivo",
                tipo="pdf",
                doc_id="PDF_1",
                nombre="Cantos_de_Upata.pdf",
            )
        ],
    )
    ficha = FichaLiterariaSchema(
        autor=AutorSchema(
            nombres="Jean",
            apellidos="Aristeguieta",
            sexo="Masculino",
            genero_principal="Poesía",
            obras=[obra],
        ),
        chunks=[
            ChunkSchema(
                chunk_id="c1",
                source_file="Cantos_de_Upata.pdf",
                order=1,
                texto="verso uno",
                doc_id="PDF_1",
                metadata={},
            )
        ],
    )
    anotar_chunks_con_destino(ficha.chunks, ficha=ficha)
    assert ficha.chunks[0].metadata["destino"] == "obra"
    assert ficha.chunks[0].metadata["titulo_destino"] == "Cantos de Upata"


def test_resolver_padre_chunk_obra():
    obra = ObraSchema(
        titulo="Los piratas",
        genero="Novela",
        fecha_publicacion="1900",
        multimedia=[
            Multimedia(enlace="x", tipo="pdf", doc_id="PDF_x", nombre="piratas.pdf")
        ],
    )
    ficha = FichaLiterariaSchema(
        autor=AutorSchema(
            nombres="A",
            apellidos="B",
            sexo="Masculino",
            genero_principal="Novela",
            obras=[obra],
        ),
    )
    chunk = ChunkSchema(
        chunk_id="c1",
        source_file="piratas.pdf",
        order=1,
        texto="texto",
        doc_id="PDF_x",
        metadata={"destino": "obra", "titulo_destino": "Los piratas"},
    )
    padre = resolver_padre_chunk(ficha, chunk, generar_id_fn=generar_id)
    assert padre is not None
    label, fid = padre
    assert label == "Obra"
    assert fid == generar_id("OBRA", "Los piratas")


def test_resolver_padre_chunk_mito_raiz():
    ficha = FichaLiterariaSchema(
        autor=None,
        mitos_leyendas=[
            MitoLeyendaSchema(
                titulo="La Sayona",
                comunidad_creadora="Llanos",
                idioma_original="español",
                tema_principal="aparecidos",
                texto_completo="Dicen que…",
                multimedia=[
                    Multimedia(enlace="sayona.pdf", tipo="pdf", nombre="sayona.pdf")
                ],
            )
        ],
    )
    chunk = ChunkSchema(
        chunk_id="c1",
        source_file="sayona.pdf",
        order=1,
        texto="fragmento largo",
        metadata={},
    )
    anotar_chunks_con_destino([chunk], ficha=ficha)
    assert chunk.metadata.get("destino") == "mito"
    padre = resolver_padre_chunk(ficha, chunk, generar_id_fn=generar_id)
    assert padre == ("MitoLeyenda", generar_id("MITO", "La Sayona"))


def test_resolver_padre_chunk_revista():
    ficha = FichaLiterariaSchema(
        autor=None,
        revistas=[
            RevistaSchema(
                titulo="El Cojo Ilustrado",
                multimedia=[
                    Multimedia(
                        enlace="/api/documentos/PDF_r/archivo",
                        tipo="pdf",
                        doc_id="PDF_r",
                        nombre="cojo.pdf",
                    )
                ],
            )
        ],
    )
    chunk = ChunkSchema(
        chunk_id="c1",
        source_file="cojo.pdf",
        order=1,
        texto="artículo",
        doc_id="PDF_r",
        metadata={"destino": "revista", "titulo_destino": "El Cojo Ilustrado"},
    )
    padre = resolver_padre_chunk(ficha, chunk, generar_id_fn=generar_id)
    assert padre == ("Revista", generar_id("REVISTA", "El Cojo Ilustrado"))


def test_texto_completo_corto_rechaza_libros():
    assert _texto_completo_corto("relato breve") == "relato breve"
    assert _texto_completo_corto("x" * 30_000) is None
    assert _texto_completo_corto(None) is None


def test_mito_conserva_texto_completo_corto_en_schema():
    mito = MitoLeyendaSchema(
        titulo="M",
        comunidad_creadora="C",
        idioma_original="es",
        tema_principal="t",
        texto_completo="Había una vez una leyenda…",
    )
    assert mito.texto_completo.startswith("Había")
