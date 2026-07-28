"""Tests: saneamiento de JSON del LLM antes de Pydantic (evita HTTP 422)."""

from __future__ import annotations

from src.ingestion.extractor import normalizar_json_antes_de_pydantic
from src.ingestion.schemas import FichaLiterariaSchema


def test_normaliza_json_pirrongelli_mal_tipado():
    """Réplica del fallo real: sexo null, imagen dict, obra en raíz, texto_completo dict."""
    raw = {
        "autor": {
            "nombres": "Oscar",
            "apellidos": "Pirrongelli Seijas",
            "sexo": None,
            "seudonimo": None,
            "fecha_nacimiento": "1934",
            "fecha_fallecimiento": None,
            "lugar_nacimiento": {
                "ciudad": "San Rafael de Orituco",
                "municipio": None,
                "estado": "Guárico",
                "pais": None,
            },
            "lugar_fallecimiento": None,
            "actividad_relevante": "Residenciado en Ciudad Bolívar.",
            "familiares_destacados": [{"nombres": None, "apellidos": None, "rol": None}],
            "tematica_principal": None,
            "genero_principal": None,
            "contexto_vivio": "Municipio Heres.",
            "imagen_autor": {
                "enlace": "http://example.com/foto.jpg",
                "tipo": "jpg",
                "restriccion": None,
            },
            "audio_voz": None,
            "multimedia": [],
        },
        "obra": {
            "titulo": "Antología de la antigua y la actual poesía guayanesa",
            "genero": "antología de poesía",
            "fecha_publicacion": "2018",
            "lugar_publicacion": {
                "ciudad": "Caracas",
                "editorial": "Fundación Editorial El Perro y la Rana",
            },
            "descripcion": "muestra de poesía del estado Bolívar",
            "texto_completo": {"enlace": None, "tipo": "pdf", "restriccion": None},
            "idioma_original": "español",
        },
        "critica": [],
        "agrupacion": [],
        "revista": [],
    }
    data = normalizar_json_antes_de_pydantic(raw)
    ficha = FichaLiterariaSchema(**data)
    assert ficha.autor is not None
    assert ficha.autor.sexo in {"Masculino", "Femenino", "Otro", "Desconocido", "masculino", "femenino"} or ficha.autor.sexo
    assert ficha.autor.genero_principal
    assert isinstance(ficha.autor.imagen_autor, (str, type(None)))
    assert len(ficha.autor.obras) == 1
    assert ficha.autor.obras[0].titulo.startswith("Antología")
    assert ficha.autor.obras[0].texto_completo is None
    assert ficha.autor.obras[0].editorial == "Fundación Editorial El Perro y la Rana"
