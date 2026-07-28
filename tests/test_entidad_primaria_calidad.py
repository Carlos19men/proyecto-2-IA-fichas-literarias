"""Tests CI-safe: intención, normalización, entidad primaria, asserts quality gate."""

from __future__ import annotations

import json
from pathlib import Path

from src.busqueda.entidad_primaria import (
    entidades_permitidas_para_imagenes,
    resolver_entidad_primaria,
)
from src.busqueda.formateador import construir_metadata_autor, formatear_contexto
from src.busqueda.intencion import (
    ROL_ATRIBUCION,
    ROL_CONTENIDO,
    ROL_IDENTIDAD,
    ROL_MITO,
    ROL_OBRAS_AUTOR,
    ROL_TEMATICO,
    detectar_intencion,
    detectar_rol,
)
from src.busqueda.normalizacion import contiene_mencion, normalizar_texto, solapamiento_tokens
from tests.test_chat_assertions import (
    assert_imagenes_permitidas,
    assert_metadata_nombre,
    evaluar_caso_quality_gate,
)

FIXTURE = Path(__file__).parent / "fixtures" / "golden_chat_quality_gate.json"


def test_normalizar_tildes_y_puntuacion():
    assert normalizar_texto("¿Quién es Oscar?") == "quien es oscar"
    assert contiene_mencion("¿Quién es Teresa Coraspe?", "Teresa Coraspe")
    assert solapamiento_tokens("Oscar Pirrongelli Seijas", "Pirrongelli") >= 0.3


def test_quien_escribio_no_es_identidad():
    assert detectar_rol("¿Quién escribió Los piratas de la sabana?") == ROL_ATRIBUCION
    assert detectar_intencion("¿Quién escribió Los piratas de la sabana?") == "obra"
    assert detectar_rol("¿Quién es Oscar Pirrongelli?") == ROL_IDENTIDAD
    assert detectar_intencion("¿Quién es Oscar Pirrongelli?") == "identidad"


def test_mito_prioritario():
    assert detectar_rol("¿Cuál es el mito de la Serpiente?") == ROL_MITO
    assert detectar_intencion("mito de la Serpiente") == "mito"


def test_obras_de_autor_y_contenido():
    assert detectar_rol("¿Qué obras escribió Teresa Coraspe?") == ROL_OBRAS_AUTOR
    assert detectar_rol("¿De qué trata Los piratas de la sabana?") == ROL_CONTENIDO
    assert detectar_intencion("¿De qué trata Los piratas de la sabana?") == "contenido"


def test_consulta_tematica_no_es_obras_de_autor():
    assert detectar_rol("¿Qué obras tratan del desamor?") == ROL_TEMATICO
    assert detectar_rol("Dame una lista de las obras que tratan sobre el Orinoco") == ROL_TEMATICO
    assert detectar_rol("¿Qué novelas hay sobre el exilio?") == ROL_TEMATICO
    assert detectar_rol("obras sobre el amor") == ROL_TEMATICO
    assert detectar_intencion("¿Qué obras tratan del desamor?") == "general"
    # Catálogo de autor sigue estricto
    assert detectar_rol("¿Qué obras escribió Teresa Coraspe?") == ROL_OBRAS_AUTOR
    assert detectar_rol("Obras de Teresa Coraspe") == ROL_OBRAS_AUTOR


def test_formateador_tematico_pide_lista():
    ctx = formatear_contexto(
        {
            "modo_tematico": True,
            "entidad_primaria_tipo": "Tematico",
            "entidad_primaria_etiqueta": "varias obras / evidencias del tema",
            "obras": [
                {"titulo": "Obra A", "descripcion": "desamor"},
                {"titulo": "Obra B", "descripcion": "amor"},
            ],
        }
    )
    assert "TEMÁTICO" in ctx or "MULTI" in ctx
    assert "Obra A" in ctx
    assert "Obra B" in ctx
    assert "SOLO con esta entidad" not in ctx


class _FakeResult:
    def __init__(self, data=None):
        self._data = data

    def single(self):
        return self._data


class _FakeSession:
    """Session mínima: no encuentra relaciones extra."""

    def run(self, cypher, **params):
        return _FakeResult(None)


def test_resolver_entidad_primaria_por_nombre():
    session = _FakeSession()
    resultados = [
        {
            "tipo": "Autor",
            "score": 0.05,
            "fuente": "vectorial",
            "nodo": {
                "fichaId": "A_JEAN",
                "nombres": "Jean",
                "apellidos": "Aristeguieta",
                "nombre_completo": "Jean Aristeguieta",
            },
        },
        {
            "tipo": "Autor",
            "score": 0.04,
            "fuente": "fulltext",
            "nodo": {
                "fichaId": "A_OSCAR",
                "nombres": "Oscar",
                "apellidos": "Pirrongelli Seijas",
                "nombre_completo": "Oscar Pirrongelli Seijas",
            },
        },
    ]
    primaria = resolver_entidad_primaria(
        session, "¿Quién es Oscar Pirrongelli?", resultados, rol=ROL_IDENTIDAD
    )
    assert primaria is not None
    assert primaria["fichaId"] == "A_OSCAR"
    assert primaria["tipo"] == "Autor"


def test_resolver_obra_sobre_autor_vectorial_en_atribucion():
    session = _FakeSession()
    resultados = [
        {
            "tipo": "Autor",
            "score": 0.09,
            "fuente": "vectorial",
            "nodo": {
                "fichaId": "A_JEAN",
                "nombre_completo": "Jean Aristeguieta",
                "nombres": "Jean",
                "apellidos": "Aristeguieta",
            },
        },
        {
            "tipo": "Obra",
            "score": 0.08,
            "fuente": "fulltext",
            "nodo": {
                "fichaId": "O_ANTO",
                "titulo": "Antología de la antigua y la actual poesía guayanesa",
            },
        },
    ]
    primaria = resolver_entidad_primaria(
        session,
        "¿Quién escribió la Antología de la antigua y la actual poesía guayanesa?",
        resultados,
        rol=ROL_ATRIBUCION,
    )
    assert primaria is not None
    assert primaria["tipo"] == "Obra"
    assert primaria["fichaId"] == "O_ANTO"


def test_resolver_mito():
    session = _FakeSession()
    resultados = [
        {
            "tipo": "Autor",
            "score": 0.1,
            "fuente": "vectorial",
            "nodo": {
                "fichaId": "A_MONTES",
                "nombre_completo": "Ramón Isidro Montes",
                "nombres": "Ramón Isidro",
                "apellidos": "Montes",
            },
        },
        {
            "tipo": "MitoLeyenda",
            "score": 0.05,
            "fuente": "fulltext",
            "nodo": {"fichaId": "M_SERP", "titulo": "La Serpiente"},
        },
    ]
    primaria = resolver_entidad_primaria(
        session, "¿Cuál es el mito de la Serpiente?", resultados, rol=ROL_MITO
    )
    assert primaria is not None
    assert primaria["tipo"] == "MitoLeyenda"
    assert primaria["fichaId"] == "M_SERP"


def test_formateador_marca_entidad_primaria_y_mito():
    ctx = formatear_contexto(
        {
            "entidad_primaria_tipo": "MitoLeyenda",
            "entidad_primaria_etiqueta": "La Serpiente",
            "mito": {
                "titulo": "La Serpiente",
                "descripcion": "Relato ancestral",
                "texto_completo": "Había una serpiente en el río.",
            },
            "mitos": [],
        }
    )
    assert "ENTIDAD PRIMARIA" in ctx
    assert "La Serpiente" in ctx
    assert "Había una serpiente" in ctx


def test_metadata_mito_sin_tarjeta():
    meta = construir_metadata_autor(
        {
            "entidad_primaria_tipo": "MitoLeyenda",
            "autor": {
                "nombres": "Ramón",
                "apellidos": "Montes",
                "nombre_completo": "Ramón Isidro Montes",
            },
        }
    )
    assert meta is None


def test_entidades_permitidas_obra_no_incluye_autor_ajeno():
    primaria = {
        "tipo": "Obra",
        "nodo": {"fichaId": "O1", "titulo": "Casa sin puertas"},
        "autor_relacionado": {
            "fichaId": "A_TERESA",
            "nombres": "Teresa",
            "apellidos": "Coraspe",
        },
    }
    datos = {
        "obra": primaria["nodo"],
        "autor": primaria["autor_relacionado"],
        "obras": [
            {"fichaId": "O_OTRA", "titulo": "Ajena"},
        ],
    }
    permitidas = entidades_permitidas_para_imagenes(primaria, datos)
    tipos_ids = {(t, n.get("fichaId")) for t, n in permitidas}
    assert ("Obra", "O1") in tipos_ids
    assert ("Autor", "A_TERESA") in tipos_ids
    assert ("Obra", "O_OTRA") not in tipos_ids


def test_quality_gate_fixture_tiene_8_casos():
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert len(cases) == 8


def test_assert_helpers_detectan_contaminacion():
    fallos = assert_metadata_nombre(
        {"nombre": "Jean Aristeguieta"},
        require_contains=["Pirrongelli"],
        forbid_contains=["Jean"],
    )
    assert fallos

    fallos_img = assert_imagenes_permitidas(
        [{"entidad_nombre": "Jean Aristeguieta", "url": "/x"}],
        allow_entidad_nombre_contains=["Pirrongelli"],
        forbid_entidad_nombre_contains=["Jean"],
    )
    assert fallos_img


def test_evaluar_caso_quality_gate_ok():
    case = {
        "id": "t",
        "require_metadata_nombre_contains": ["Pirrongelli"],
        "forbid_metadata_nombre_contains": ["Jean"],
        "require_fuente_nombre_contains_any": ["Pirrongelli"],
        "require_respuesta_contains_any": ["Pirrongelli"],
        "forbid_respuesta_contains": ["Jean Aristeguieta"],
        "imagenes": {
            "allow_entidad_nombre_contains": ["Pirrongelli"],
            "forbid_entidad_nombre_contains": ["Jean"],
        },
    }
    resp = {
        "metadata": {"nombre": "Oscar Pirrongelli"},
        "fuentes": [{"tipo": "Autor", "nombre": "Oscar Pirrongelli"}],
        "respuesta_texto": "Oscar Pirrongelli es un poeta.",
        "imagenes_relacionadas": [
            {"entidad_nombre": "Oscar Pirrongelli", "url": "/api/multimedia/1/archivo"}
        ],
    }
    ev = evaluar_caso_quality_gate(case, resp)
    assert ev["ok"] is True


def test_filtrar_fuentes_excluye_criticas_y_mitos_ajenos():
    from src.busqueda.buscador import filtrar_resultados_para_fuentes

    resultados = [
        {
            "tipo": "Obra",
            "score": 0.2,
            "nodo": {"fichaId": "O_PIR", "titulo": "Los piratas de la sabana"},
        },
        {
            "tipo": "Autor",
            "score": 0.15,
            "nodo": {
                "fichaId": "A_PER",
                "nombres": "Celestino",
                "apellidos": "Peraza",
            },
        },
        {
            "tipo": "Chunk",
            "score": 0.14,
            "nodo": {"chunk_id": "c1", "doc_id": "PDF_PIR", "texto": "piratas"},
        },
        {
            "tipo": "Critica",
            "score": 0.13,
            "nodo": {"fichaId": "C_TER", "titulo": "La geografía lírica de Teresa Coraspe"},
        },
        {
            "tipo": "MitoLeyenda",
            "score": 0.12,
            "nodo": {"fichaId": "M_SER", "titulo": "La Serpiente de Siete Cabezas"},
        },
        {
            "tipo": "Critica",
            "score": 0.11,
            "nodo": {"fichaId": "C_JEAN", "titulo": "La geografia lirica de Jean Aristeguieta"},
        },
        {
            "tipo": "Chunk",
            "score": 0.1,
            "nodo": {"chunk_id": "c2", "doc_id": "PDF_OTRO", "texto": "ajeno"},
        },
    ]
    filtrados = filtrar_resultados_para_fuentes(
        resultados,
        ficha_ids_permitidos={"O_PIR", "A_PER"},
        doc_ids_permitidos={"PDF_PIR"},
    )
    tipos_nombres = [
        (r["tipo"], (r["nodo"].get("titulo") or r["nodo"].get("apellidos") or r["nodo"].get("doc_id")))
        for r in filtrados
    ]
    assert ("Obra", "Los piratas de la sabana") in tipos_nombres
    assert ("Autor", "Peraza") in tipos_nombres
    assert ("Chunk", "PDF_PIR") in tipos_nombres
    assert all(r["tipo"] not in {"Critica", "MitoLeyenda"} for r in filtrados)
    assert all(
        (r.get("nodo") or {}).get("doc_id") != "PDF_OTRO"
        for r in filtrados
        if r["tipo"] == "Chunk"
    )
