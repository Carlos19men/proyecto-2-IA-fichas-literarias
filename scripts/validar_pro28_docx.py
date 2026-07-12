"""
Validacion PRO-28 (objetivos de Cristian):
1. Aceptar .docx (conversion en backend).
2. Ejecucion completa para ficha de persona, mitos/leyendas y revista.
3. Dos autores a la vez sin conflicto (una ficha por archivo).

Genera fixtures .docx en memoria, los envia a /api/extraer-texto-doc y luego a
/api/generar-ficha, verificando el tipo detectado en cada caso.

Uso: python scripts/validar_pro28_docx.py --api-url http://127.0.0.1:8000
"""
import io
import json
import sys
import urllib.request
import uuid

from docx import Document

API = sys.argv[sys.argv.index("--api-url") + 1] if "--api-url" in sys.argv else "http://127.0.0.1:8000"

FICHA_AUTOR = """Autor: Ramon Isidro Montes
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

FICHA_AUTOR_2 = """Autor: Teresa Coraspe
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

Critica: Ana Rojas (1970). Sobre Cronicas del Orinoco. Papel Literario, Caracas.
"""

FICHA_MITOS = """Mitos y leyendas
Titulo: La Sayona
Comunidad creadora: Tradicion oral popular del Estado Bolivar
Lugar de difusion: Ciudad Bolivar, Bolivar, Venezuela
Idioma original: Espanol
Tema principal del mito o leyenda: Aparicion femenina que castiga a los hombres infieles.
Texto completo del mito o leyenda: Cuentan los pobladores que en las noches oscuras aparece una mujer vestida de blanco que persigue a los hombres que enganan a sus esposas.
"""

FICHA_REVISTA = """Revista: Horizontes
Titulo: Revista Horizontes
Fecha de primer numero: 1960
Fecha de ultimo numero: 1965
Numeros publicados: 12 numeros
Lugar de publicacion: Ciudad Bolivar
Director: Juan Perez
Secciones: Poesia, narrativa, ensayo
"""


def texto_a_docx_bytes(texto: str) -> bytes:
    doc = Document()
    for linea in texto.split("\n"):
        doc.add_paragraph(linea)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def post_multipart_docx(nombre: str, contenido: bytes) -> dict:
    boundary = uuid.uuid4().hex
    cuerpo = io.BytesIO()
    cuerpo.write(f"--{boundary}\r\n".encode())
    cuerpo.write(
        f'Content-Disposition: form-data; name="archivo"; filename="{nombre}"\r\n'.encode()
    )
    cuerpo.write(b"Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document\r\n\r\n")
    cuerpo.write(contenido)
    cuerpo.write(f"\r\n--{boundary}--\r\n".encode())
    datos = cuerpo.getvalue()

    req = urllib.request.Request(
        f"{API}/api/extraer-texto-doc",
        data=datos,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode())


def post_json(path: str, payload: dict, timeout: int = 300) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{API}{path}", data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def generar_desde_docx(nombre: str, texto: str) -> dict:
    docx_bytes = texto_a_docx_bytes(texto)
    conv = post_multipart_docx(nombre, docx_bytes)
    texto_extraido = conv["texto"]
    assert texto_extraido.strip(), f"{nombre}: texto vacio tras conversion docx"
    ficha = post_json("/api/generar-ficha", {"texto": texto_extraido, "modelo": "llama3"})
    return ficha


def resumen(ficha: dict) -> str:
    autor = ficha.get("autor", {})
    return (
        f"autor='{autor.get('nombres')} {autor.get('apellidos')}' | "
        f"obras={len(autor.get('obras', []))} | criticas={len(autor.get('criticas', []))} | "
        f"revistas={len(ficha.get('revistas', []))} | mitos={len(ficha.get('mitos_leyendas', []))}"
    )


def main() -> int:
    print(f"API: {API}\n")

    print("[OBJ 1+2] Ficha de PERSONA desde .docx ...")
    fa = generar_desde_docx("montes.docx", FICHA_AUTOR)
    print("   " + resumen(fa))
    assert fa["autor"]["apellidos"].lower() == "montes", "No detecto al autor Montes"

    print("\n[OBJ 2] Ficha de MITOS Y LEYENDAS desde .docx ...")
    fm = generar_desde_docx("sayona.docx", FICHA_MITOS)
    print("   " + resumen(fm))
    assert len(fm.get("mitos_leyendas", [])) >= 1, "No se detecto mito/leyenda"
    print(f"   mito: {fm['mitos_leyendas'][0].get('titulo')}")

    print("\n[OBJ 2] Ficha de REVISTA desde .docx ...")
    fr = generar_desde_docx("horizontes.docx", FICHA_REVISTA)
    print("   " + resumen(fr))
    assert len(fr.get("revistas", [])) >= 1, "No se detecto revista"
    print(f"   revista: {fr['revistas'][0].get('titulo')}")

    print("\n[OBJ 3] DOS AUTORES a la vez (procesados por separado) ...")
    f1 = generar_desde_docx("montes.docx", FICHA_AUTOR)
    f2 = generar_desde_docx("coraspe.docx", FICHA_AUTOR_2)
    a1 = f"{f1['autor']['nombres']} {f1['autor']['apellidos']}".strip()
    a2 = f"{f2['autor']['nombres']} {f2['autor']['apellidos']}".strip()
    print(f"   Ficha 1: {a1}")
    print(f"   Ficha 2: {a2}")
    assert "montes" in a1.lower(), "Ficha 1 no es Montes"
    assert "coraspe" in a2.lower(), "Ficha 2 no es Coraspe"
    assert a1.lower() != a2.lower(), "Las dos fichas se mezclaron (conflicto)"

    print("\nOK: los 3 objetivos se cumplen (docx, tipos de ficha, dos autores sin conflicto).")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        raise SystemExit(1)
