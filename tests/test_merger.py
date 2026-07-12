"""
Tests unitarios de src/ingestion/merger.py.

Construyen FichaLiterariaSchema directamente (sin pasar por el LLM) para
probar las reglas de fusión de forma rápida y determinística.
"""
import pytest

from src.ingestion.merger import adjuntar_multimedia, fusionar_fichas, tipo_multimedia_por_extension
from src.ingestion.schemas import (
    AutorSchema,
    CriticaSchema,
    FichaLiterariaSchema,
    MitoLeyendaSchema,
    Multimedia,
    ObraSchema,
)


def _autor(**overrides) -> AutorSchema:
    base = dict(
        nombres="Ramon Isidro",
        apellidos="Montes",
        sexo="Masculino",
        genero_principal="Poesia",
        obras=[],
        criticas=[],
        multimedia=[],
    )
    base.update(overrides)
    return AutorSchema(**base)


def _ficha(**overrides) -> FichaLiterariaSchema:
    autor = overrides.pop("autor", None) or _autor()
    return FichaLiterariaSchema(autor=autor, **overrides)


def test_fusion_sin_conflictos_combina_campos_complementarios():
    ficha1 = _ficha(autor=_autor(fecha_nacimiento=None, actividad_relevante="Poeta de Upata."))
    ficha2 = _ficha(autor=_autor(fecha_nacimiento="1920", actividad_relevante=None))

    resultado = fusionar_fichas([("bio.docx", ficha1), ("datos.docx", ficha2)])

    assert resultado.ficha.autor.fecha_nacimiento == "1920"
    assert resultado.ficha.autor.actividad_relevante == "Poeta de Upata."
    assert resultado.conflictos == []
    assert resultado.archivos_procesados == ["bio.docx", "datos.docx"]


def test_fusion_con_valores_distintos_registra_conflicto_y_gana_el_primero():
    ficha1 = _ficha(autor=_autor(fecha_nacimiento="1920"))
    ficha2 = _ficha(autor=_autor(fecha_nacimiento="1925"))

    resultado = fusionar_fichas([("archivo_a.docx", ficha1), ("archivo_b.docx", ficha2)])

    assert resultado.ficha.autor.fecha_nacimiento == "1920"
    assert len(resultado.conflictos) == 1
    conflicto = resultado.conflictos[0]
    assert conflicto.campo == "autor.fecha_nacimiento"
    assert conflicto.valores == [
        {"valor": "1920", "origen": "archivo_a.docx"},
        {"valor": "1925", "origen": "archivo_b.docx"},
    ]


def test_fusion_texto_largo_gana_el_mas_completo():
    corto = "Poeta."
    largo = "Poeta y educador de la region de Guayana, autor de varios libros."
    ficha1 = _ficha(autor=_autor(actividad_relevante=corto))
    ficha2 = _ficha(autor=_autor(actividad_relevante=largo))

    resultado = fusionar_fichas([("a.docx", ficha1), ("b.docx", ficha2)])

    assert resultado.ficha.autor.actividad_relevante == largo


def test_fusion_deduplica_obras_por_titulo():
    obra_comun = ObraSchema(titulo="Cantos de Upata", genero="Poesia", fecha_publicacion="1950")
    obra_nueva = ObraSchema(titulo="Otro Libro", genero="Poesia", fecha_publicacion="1955")

    ficha1 = _ficha(autor=_autor(obras=[obra_comun]))
    ficha2 = _ficha(autor=_autor(obras=[obra_comun.model_copy(), obra_nueva]))

    resultado = fusionar_fichas([("a.docx", ficha1), ("b.docx", ficha2)])

    titulos = sorted(o.titulo for o in resultado.ficha.autor.obras)
    assert titulos == ["Cantos de Upata", "Otro Libro"]


def test_fusion_deduplica_criticas_por_autor_y_titulo():
    critica = CriticaSchema(
        tipo="reseña",
        autor="Luis Barrios",
        titulo="Sobre Cantos de Upata",
        fecha_publicacion="1955",
        referencia_bibliografica="Revista Cultura",
    )
    ficha1 = _ficha(autor=_autor(criticas=[critica]))
    ficha2 = _ficha(autor=_autor(criticas=[critica.model_copy()]))

    resultado = fusionar_fichas([("a.docx", ficha1), ("b.docx", ficha2)])

    assert len(resultado.ficha.autor.criticas) == 1


def test_fusion_concatena_mitos_y_no_falla_con_tipos_mixtos():
    ficha_autor = _ficha(autor=_autor())
    mito = MitoLeyendaSchema(
        titulo="La Sayona",
        comunidad_creadora="Tradicion oral",
        idioma_original="Español",
        tema_principal="Aparicion",
    )
    ficha_mito = _ficha(autor=_autor(nombres="desconocido", apellidos="desconocido"), mitos_leyendas=[mito])

    resultado = fusionar_fichas([("autor.docx", ficha_autor), ("mito.docx", ficha_mito)])

    assert len(resultado.ficha.mitos_leyendas) == 1
    assert resultado.ficha.mitos_leyendas[0].titulo == "La Sayona"
    # El nombre del autor real (no vacio) gana sobre "desconocido".
    assert resultado.ficha.autor.nombres == "Ramon Isidro"


def test_fusion_de_una_sola_ficha_no_genera_conflictos():
    ficha = _ficha()
    resultado = fusionar_fichas([("unico.docx", ficha)])

    assert resultado.conflictos == []
    assert resultado.archivos_procesados == ["unico.docx"]
    assert resultado.ficha.autor.nombres == "Ramon Isidro"


def test_fusionar_fichas_lanza_error_si_lista_vacia():
    with pytest.raises(ValueError):
        fusionar_fichas([])


def test_adjuntar_multimedia_agrega_sin_duplicar():
    ficha = _ficha(autor=_autor(multimedia=[Multimedia(enlace="ya_existente.jpg", tipo="imagen")]))

    resultado = adjuntar_multimedia(
        ficha,
        [
            {"nombre": "ya_existente.jpg", "tipo": "imagen"},
            {"nombre": "voz.mp3", "tipo": "audio"},
        ],
    )

    enlaces = sorted(m.enlace for m in resultado.autor.multimedia)
    assert enlaces == ["voz.mp3", "ya_existente.jpg"]


@pytest.mark.parametrize(
    "nombre,tipo_esperado",
    [
        ("foto.jpg", "imagen"),
        ("foto.PNG", "imagen"),
        ("entrevista.mp3", "audio"),
        ("documental.mp4", "video"),
        ("obra.pdf", "pdf"),
        ("archivo.raro", "otro"),
    ],
)
def test_tipo_multimedia_por_extension(nombre, tipo_esperado):
    assert tipo_multimedia_por_extension(nombre) == tipo_esperado
