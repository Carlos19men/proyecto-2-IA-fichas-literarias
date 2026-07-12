"""
Validacion E2E de la agrupacion de archivos en una sola ficha (PRO-28 - fase 2).

Cubre:
1. Grupo de 2 archivos del MISMO autor -> una sola ficha con datos combinados
   y conflicto detectado cuando dos archivos aportan valores distintos.
2. Autor + su foto -> ficha con multimedia poblada (sin pasar la foto al LLM).
3. Deteccion de entidad devuelve claves DISTINTAS para 2 autores reales
   distintos (condicion necesaria para que el frontend los mantenga en
   grupos separados en vez de fusionarlos).

Uso: python scripts/validar_agrupacion_e2e.py --api-url http://127.0.0.1:8000
"""
import json
import sys
import urllib.request

API = sys.argv[sys.argv.index("--api-url") + 1] if "--api-url" in sys.argv else "http://127.0.0.1:8000"

# Dos archivos del MISMO autor: uno con la biografia base, otro que aporta
# datos complementarios (obra adicional) y UNA fecha de nacimiento distinta,
# a proposito, para verificar que el conflicto se detecta y no se pierde el dato.
FICHA_MONTES_PARTE1 = """Autor: Ramon Isidro Montes
Nombres: Ramon Isidro
Apellidos: Montes
Sexo: Masculino
Fecha de nacimiento: 1920
Lugar de nacimiento: Upata, Bolivar, Venezuela

Actividad relevante que haya realizado el autor: Poeta y educador de la region de Guayana.

Tematica principal desarrollada en su obra: La identidad guayanesa y el paisaje del sur.

Genero principal cultivado: Poesia

Titulo: Cantos de Upata
Genero: Poesia
Fecha de publicacion: 1950
Lugar de publicacion: Upata
Editorial: Imprenta Regional
Idioma original: Espanol

Critica: Luis Barrios (1955). Resena de Cantos de Upata. Revista Cultura, Ciudad Bolivar.
"""

FICHA_MONTES_PARTE2 = """Autor: Ramon Isidro Montes
Nombres: Ramon Isidro
Apellidos: Montes
Sexo: Masculino
Fecha de nacimiento: 1921
Lugar de nacimiento: Upata, Bolivar, Venezuela

Actividad relevante que haya realizado el autor: Poeta y educador de la region de Guayana.

Tematica principal desarrollada en su obra: La identidad guayanesa y el paisaje del sur.

Genero principal cultivado: Poesia

Titulo: Voces del Yuruari
Genero: Poesia
Fecha de publicacion: 1958
Lugar de publicacion: Upata
Editorial: Imprenta Regional
Idioma original: Espanol
"""

FICHA_CORASPE = """Autor: Teresa Coraspe
Nombres: Teresa
Apellidos: Coraspe
Sexo: Femenino
Fecha de nacimiento: 1935
Lugar de nacimiento: Ciudad Bolivar, Bolivar, Venezuela

Actividad relevante que haya realizado el autor: Narradora y cronista de la vida guayanesa.

Tematica principal desarrollada en su obra: La mujer y la memoria del Orinoco.

Genero principal cultivado: Narrativa

Titulo: Cronicas del Orinoco
Genero: Narrativa
Fecha de publicacion: 1968
Lugar de publicacion: Ciudad Bolivar
Editorial: Editorial Guayana
Idioma original: Espanol
"""


def post_json(path: str, payload: dict, timeout: int = 300) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{API}{path}", data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def main() -> int:
    print(f"API: {API}\n")

    # 1. Grupo de 2 archivos del mismo autor -> una sola ficha fusionada.
    print("[1] Grupo de 2 archivos del MISMO autor (Montes) -> 1 sola ficha ...")
    respuesta = post_json(
        "/api/generar-ficha-grupo",
        {
            "archivos": [
                {"nombre": "montes_parte1.txt", "texto": FICHA_MONTES_PARTE1},
                {"nombre": "montes_parte2.txt", "texto": FICHA_MONTES_PARTE2},
            ],
            "modelo": "llama3",
        },
    )
    ficha = respuesta["ficha"]
    autor = ficha["autor"]
    obras = autor.get("obras", [])
    titulos = sorted(o["titulo"] for o in obras)
    print(f"   autor: {autor['nombres']} {autor['apellidos']}")
    print(f"   obras combinadas: {titulos}")
    print(f"   conflictos detectados: {respuesta['conflictos']}")
    assert autor["apellidos"].lower() == "montes"
    assert titulos == ["Cantos de Upata", "Voces del Yuruari"], "Las obras de ambos archivos deben combinarse"
    assert len(respuesta["conflictos"]) == 1, "Debe detectarse el conflicto de fecha_nacimiento"
    assert respuesta["conflictos"][0]["campo"] == "autor.fecha_nacimiento"
    assert autor["fecha_nacimiento"] == "1920", "Ante conflicto debe ganar el primer archivo"

    # 2. Autor + foto -> multimedia poblada sin pasar la imagen al LLM.
    print("\n[2] Autor + foto -> ficha con multimedia poblada ...")
    respuesta2 = post_json(
        "/api/generar-ficha-grupo",
        {
            "archivos": [{"nombre": "montes.txt", "texto": FICHA_MONTES_PARTE1}],
            "multimedia": [{"nombre": "montes_foto.jpg"}],
            "modelo": "llama3",
        },
    )
    multimedia = respuesta2["ficha"]["autor"].get("multimedia", [])
    print(f"   multimedia adjunta: {multimedia}")
    assert any(m["enlace"] == "montes_foto.jpg" and m["tipo"] == "imagen" for m in multimedia)

    # 3. Deteccion de entidad: dos autores reales deben dar claves DISTINTAS
    #    (condicion necesaria para que el frontend NO los agrupe).
    print("\n[3] Deteccion de entidad para 2 autores distintos (no deben agruparse) ...")
    d1 = post_json("/api/detectar-entidad", {"texto": FICHA_MONTES_PARTE1, "modelo": "llama3"})
    d2 = post_json("/api/detectar-entidad", {"texto": FICHA_CORASPE, "modelo": "llama3"})
    print(f"   archivo 1 -> tipo={d1['tipo']} clave={d1['clave']!r}")
    print(f"   archivo 2 -> tipo={d2['tipo']} clave={d2['clave']!r}")
    assert d1["tipo"] == "autor" and d2["tipo"] == "autor"
    assert d1["clave"] and d2["clave"], "Ambos archivos deben producir una clave de autor"
    assert d1["clave"].strip().lower() != d2["clave"].strip().lower(), "Los autores no deben compartir clave"

    print("\nOK: agrupacion, fusion, conflictos, multimedia y deteccion de entidad funcionan como se espera.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as e:
        print(f"FALLO DE VALIDACION: {e}", file=sys.stderr)
        raise SystemExit(1)
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        raise SystemExit(1)
