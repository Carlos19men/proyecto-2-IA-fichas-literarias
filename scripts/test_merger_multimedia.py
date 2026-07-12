"""
Test unitario: adjuntar_multimedia asocia archivos al contexto correcto.

Caso real: "Coraspe, Vuelvo con mis huesos, portada.jpg" debe ir a la
obra "Vuelvo con mis huesos", no al autor.

Uso:
    python scripts/test_merger_multimedia.py
"""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.ingestion.merger import adjuntar_multimedia
from src.ingestion.schemas import (
    FichaLiterariaSchema, AutorSchema, ObraSchema, MitoLeyendaSchema
)


def build_ficha_autor():
    autor = AutorSchema(
        nombres="Teresa",
        apellidos="Coraspe",
        sexo="Femenino",
        genero_principal="poesia",
        obras=[
            ObraSchema(titulo="Vuelvo con mis huesos", genero="poesia", fecha_publicacion="2010"),
            ObraSchema(titulo="Este silencio siempre", genero="poesia", fecha_publicacion="2015"),
        ],
        criticas=[],
    )
    return FichaLiterariaSchema(autor=autor)


def build_ficha_mito():
    return FichaLiterariaSchema(
        autor=None,
        mitos_leyendas=[
            MitoLeyendaSchema(
                titulo="El cocuyo y la zarzamora",
                comunidad_creadora="Pemon",
                idioma_original="espanol",
                tema_principal="naturaleza",
            )
        ],
    )


PASS = "[OK]"
FAIL = "[FAIL]"


def test_multimedia_va_a_obra():
    """La portada de 'Vuelvo con mis huesos' debe asociarse a esa obra, no al autor."""
    ficha = build_ficha_autor()
    ficha = adjuntar_multimedia(ficha, [
        {"nombre": "Coraspe, Vuelvo con mis huesos, portada.jpg", "tipo": "imagen"},
    ])
    obra_multimedia = ficha.autor.obras[0].multimedia
    autor_multimedia = ficha.autor.multimedia

    ok = len(obra_multimedia) == 1 and len(autor_multimedia) == 0
    label = PASS if ok else FAIL
    print(f"{label} portada -> obra 'Vuelvo con mis huesos'")
    if not ok:
        print(f"     obra.multimedia={obra_multimedia}")
        print(f"     autor.multimedia={autor_multimedia}")
    return ok


def test_imagen_sin_match_va_a_autor():
    """Una foto genérica del autor (sin match con ninguna obra) debe ir al autor."""
    ficha = build_ficha_autor()
    ficha = adjuntar_multimedia(ficha, [
        {"nombre": "Teresa Coraspe, retrato.jpg", "tipo": "imagen"},
    ])
    obra_multimedia = ficha.autor.obras[0].multimedia
    autor_multimedia = ficha.autor.multimedia

    ok = len(autor_multimedia) == 1 and len(obra_multimedia) == 0
    label = PASS if ok else FAIL
    print(f"{label} retrato generico -> autor")
    if not ok:
        print(f"     obra.multimedia={obra_multimedia}")
        print(f"     autor.multimedia={autor_multimedia}")
    return ok


def test_multimedia_en_ficha_sin_autor():
    """En fichas de mito/leyenda la multimedia va al primer mito."""
    ficha = build_ficha_mito()
    ficha = adjuntar_multimedia(ficha, [
        {"nombre": "ilustracion_cocuyo.jpg", "tipo": "imagen"},
    ])
    mito_multimedia = ficha.mitos_leyendas[0].multimedia
    ok = len(mito_multimedia) == 1
    label = PASS if ok else FAIL
    print(f"{label} imagen -> primer mito/leyenda")
    if not ok:
        print(f"     mito.multimedia={mito_multimedia}")
    return ok


def test_portada_segunda_obra():
    """La portada de 'Este silencio' debe ir a la segunda obra."""
    ficha = build_ficha_autor()
    ficha = adjuntar_multimedia(ficha, [
        {"nombre": "Este silencio siempre, portada.jpg", "tipo": "imagen"},
    ])
    obra2_multimedia = ficha.autor.obras[1].multimedia
    autor_multimedia = ficha.autor.multimedia

    ok = len(obra2_multimedia) == 1 and len(autor_multimedia) == 0
    label = PASS if ok else FAIL
    print(f"{label} portada -> obra 'Este silencio siempre'")
    if not ok:
        print(f"     obra2.multimedia={obra2_multimedia}")
        print(f"     autor.multimedia={autor_multimedia}")
    return ok


if __name__ == "__main__":
    print("=== Test: adjuntar_multimedia con Dice similarity ===\n")
    results = [
        test_multimedia_va_a_obra(),
        test_imagen_sin_match_va_a_autor(),
        test_multimedia_en_ficha_sin_autor(),
        test_portada_segunda_obra(),
    ]
    ok = sum(results)
    total = len(results)
    print(f"\n=== Resultado: {ok}/{total} tests correctos ===")
    sys.exit(0 if ok == total else 1)
