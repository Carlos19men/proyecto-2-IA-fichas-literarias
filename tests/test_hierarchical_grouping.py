"""Tests PRO-33: destinos explícitos de multimedia y convención de rutas."""
from __future__ import annotations

import pytest

from src.ingestion.merger import adjuntar_multimedia
from src.ingestion.schemas import (
    AutorSchema,
    FichaLiterariaSchema,
    MitoLeyendaSchema,
    Multimedia,
    ObraSchema,
)


def _autor(**overrides) -> AutorSchema:
    base = dict(
        nombres="Celestino",
        apellidos="Peraza",
        sexo="Masculino",
        genero_principal="Novela",
        obras=[],
        criticas=[],
        multimedia=[],
    )
    base.update(overrides)
    return AutorSchema(**base)


def _ficha_autor(**overrides) -> FichaLiterariaSchema:
    autor = overrides.pop("autor", None) or _autor()
    return FichaLiterariaSchema(autor=autor, **overrides)


# ── Convención de rutas (espejo de apps/web/src/lib/file-tree.ts) ──────


def segmentos_de_ruta(ruta: str) -> list[str]:
    return [p for p in ruta.replace("\\", "/").split("/") if p]


def carpeta_de(ruta: str) -> str | None:
    partes = segmentos_de_ruta(ruta)
    return partes[0] if len(partes) > 1 else None


def hijo_de_ruta(ruta: str) -> str | None:
    partes = segmentos_de_ruta(ruta)
    return partes[1] if len(partes) >= 3 else None


@pytest.mark.parametrize(
    "ruta,carpeta,hijo",
    [
        ("bio.docx", None, None),
        ("Autor/bio.docx", "Autor", None),
        ("Autor/retrato.jpg", "Autor", None),
        ("Autor/Los_piratas/portada.jpg", "Autor", "Los_piratas"),
        ("Autor/Los_piratas/libro.pdf", "Autor", "Los_piratas"),
        ("MitoX/ilustracion.jpg", "MitoX", None),
    ],
)
def test_convencion_rutas_jerarquicas(ruta, carpeta, hijo):
    assert carpeta_de(ruta) == carpeta
    assert hijo_de_ruta(ruta) == hijo


def test_destino_explicito_obra_crea_stub_y_adjunta():
    ficha = _ficha_autor()
    resultado = adjuntar_multimedia(
        ficha,
        [
            {"nombre": "retrato.jpg", "tipo": "imagen", "destino": "autor"},
            {
                "nombre": "portada.jpg",
                "tipo": "imagen",
                "destino": "obra",
                "titulo_destino": "Los piratas de la sabana",
            },
        ],
    )
    assert [m.enlace for m in resultado.autor.multimedia] == ["retrato.jpg"]
    assert len(resultado.autor.obras) == 1
    assert resultado.autor.obras[0].titulo == "Los piratas de la sabana"
    assert [m.enlace for m in resultado.autor.obras[0].multimedia] == ["portada.jpg"]


def test_destino_obra_reutiliza_obra_existente_por_titulo():
    obra = ObraSchema(
        titulo="Los piratas de la sabana",
        genero="Novela",
        fecha_publicacion="1890",
        multimedia=[],
    )
    ficha = _ficha_autor(autor=_autor(obras=[obra]))
    resultado = adjuntar_multimedia(
        ficha,
        [
            {
                "nombre": "portada.jpg",
                "destino": "obra",
                "titulo_destino": "Los_piratas_de_la_sabana",
            }
        ],
    )
    assert len(resultado.autor.obras) == 1
    assert resultado.autor.obras[0].multimedia[0].enlace == "portada.jpg"


def test_destino_mito_sin_autor():
    mito = MitoLeyendaSchema(
        titulo="La Sayona",
        comunidad_creadora="Oral",
        idioma_original="Español",
        tema_principal="Aparicion",
        multimedia=[],
    )
    ficha = FichaLiterariaSchema(autor=None, mitos_leyendas=[mito])
    resultado = adjuntar_multimedia(
        ficha,
        [{"nombre": "ilustracion.jpg", "destino": "mito"}],
    )
    assert resultado.autor is None
    assert [m.enlace for m in resultado.mitos_leyendas[0].multimedia] == ["ilustracion.jpg"]


def test_destino_critica_no_rompe_cae_a_autor():
    """Crítica no tiene multimedia en schema v1; no debe fallar."""
    ficha = _ficha_autor()
    resultado = adjuntar_multimedia(
        ficha,
        [{"nombre": "critica.pdf", "tipo": "pdf", "destino": "critica"}],
    )
    # Sin match Dice a obra → raíz autor
    assert any(m.enlace == "critica.pdf" for m in resultado.autor.multimedia)


def test_sin_destino_dice_a_obra():
    obra = ObraSchema(
        titulo="Cantos de Upata",
        genero="Poesia",
        fecha_publicacion="1950",
        multimedia=[],
    )
    ficha = _ficha_autor(autor=_autor(obras=[obra]))
    resultado = adjuntar_multimedia(
        ficha,
        [{"nombre": "cantos_de_upata_portada.jpg", "tipo": "imagen"}],
    )
    assert resultado.autor.obras[0].multimedia[0].enlace == "cantos_de_upata_portada.jpg"
    assert resultado.autor.multimedia == []


def test_destino_autor_pdf_homonimo_va_a_obra():
    """Bug: destino=autor (raíz UI) no debe saltarse el match por nombre del PDF."""
    obra = ObraSchema(
        titulo="Los piratas de la sabana",
        genero="Novela",
        fecha_publicacion="1896",
        multimedia=[],
    )
    ficha = _ficha_autor(autor=_autor(obras=[obra]))
    resultado = adjuntar_multimedia(
        ficha,
        [
            {
                "nombre": "Los_piratas_de_la_sabana.pdf",
                "tipo": "pdf",
                "doc_id": "PDF_piratas",
                "enlace": "/api/documentos/PDF_piratas/archivo",
                "destino": "autor",
            }
        ],
    )
    assert resultado.autor.multimedia == []
    assert len(resultado.autor.obras[0].multimedia) == 1
    assert resultado.autor.obras[0].multimedia[0].doc_id == "PDF_piratas"


def test_destino_autor_retrato_sigue_en_autor():
    obra = ObraSchema(
        titulo="Los piratas de la sabana",
        genero="Novela",
        fecha_publicacion="1896",
        multimedia=[],
    )
    ficha = _ficha_autor(autor=_autor(obras=[obra]))
    resultado = adjuntar_multimedia(
        ficha,
        [{"nombre": "retrato_celestino.jpg", "tipo": "imagen", "destino": "autor"}],
    )
    assert any(m.enlace == "retrato_celestino.jpg" for m in resultado.autor.multimedia)
    assert resultado.autor.obras[0].multimedia == []


def test_destino_obra_sin_titulo_hace_dice():
    obra = ObraSchema(
        titulo="Cicapra",
        genero="Novela",
        fecha_publicacion="1903",
        multimedia=[],
    )
    ficha = _ficha_autor(autor=_autor(obras=[obra]))
    resultado = adjuntar_multimedia(
        ficha,
        [
            {
                "nombre": "Cicapra.pdf",
                "tipo": "pdf",
                "doc_id": "PDF_cicapra",
                "destino": "obra",
            }
        ],
    )
    assert resultado.autor.obras[0].multimedia[0].doc_id == "PDF_cicapra"


def test_pdf_con_doc_id_y_destino_obra():
    ficha = _ficha_autor()
    resultado = adjuntar_multimedia(
        ficha,
        [
            {
                "nombre": "libro.pdf",
                "tipo": "pdf",
                "doc_id": "PDF_abc",
                "enlace": "/api/documentos/PDF_abc/archivo",
                "destino": "obra",
                "titulo_destino": "Los piratas",
            }
        ],
    )
    media = resultado.autor.obras[0].multimedia[0]
    assert media.doc_id == "PDF_abc"
    assert media.enlace == "/api/documentos/PDF_abc/archivo"
