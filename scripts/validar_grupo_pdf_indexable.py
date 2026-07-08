"""
Valida el flujo `preparar-lote` + `generar-ficha-grupo` para un grupo con:
- una ficha .docx de autor
- un PDF largo del mismo autor

Verifica que:
1. el .docx genere la ficha;
2. el PDF largo se adjunte como multimedia;
3. los chunks del PDF largo se conserven en `ficha.chunks`.
"""
import os
import sys
import time

import requests

BASE = "http://localhost:8000"
DICCIONARIO = r"C:\Users\santi\Downloads\Diccionario\Diccionario\Diccionario"

DOCX_AUTOR = os.path.join(DICCIONARIO, "Montes, Ramón Isidro", "Montes, Ramón Isidro.docx")
PDF_LIBRO = os.path.join(DICCIONARIO, "Montes, Ramón Isidro", "Montes, Ensayos poéticos y literarios, libro.pdf")


def esperar_servidor() -> None:
    for _ in range(10):
        try:
            r = requests.get(f"{BASE}/", timeout=3)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError("El servidor no respondió a tiempo.")


def preparar_lote():
    files = []
    abiertos = []
    try:
        for ruta in (DOCX_AUTOR, PDF_LIBRO):
            f = open(ruta, "rb")
            abiertos.append(f)
            files.append(("archivos", (os.path.basename(ruta), f, "application/octet-stream")))
        r = requests.post(f"{BASE}/api/preparar-lote", files=files, timeout=120)
        r.raise_for_status()
        return r.json()["archivos"]
    finally:
        for f in abiertos:
            f.close()


def generar_grupo(archivo_ids):
    payload = {
        "archivo_ids": archivo_ids,
        "modelo": "llama3",
    }
    r = requests.post(f"{BASE}/api/generar-ficha-grupo", json=payload, timeout=180)
    r.raise_for_status()
    return r.json()


def main():
    print("=== Validación grupo con PDF indexable ===\n")
    esperar_servidor()

    resultados = preparar_lote()
    if len(resultados) != 2:
        print(f"[FAIL] preparar-lote devolvió {len(resultados)} archivos, esperado 2")
        sys.exit(1)

    docx = next((r for r in resultados if r["nombre"].lower().endswith(".docx")), None)
    pdf = next((r for r in resultados if r["nombre"].lower().endswith(".pdf")), None)
    if not docx or not pdf:
        print("[FAIL] No se encontraron resultados para .docx y .pdf")
        sys.exit(1)

    if docx["estado"] != "listo":
        print(f"[FAIL] El .docx no quedó listo: {docx['estado']}")
        sys.exit(1)
    if pdf["estado"] != "demasiado_largo" or pdf["n_chunks"] <= 0:
        print(f"[FAIL] El PDF no quedó indexable: estado={pdf['estado']} n_chunks={pdf['n_chunks']}")
        sys.exit(1)

    data = generar_grupo([docx["archivo_id"], pdf["archivo_id"]])
    ficha = data.get("ficha", {})
    chunks = ficha.get("chunks", [])
    autor = ficha.get("autor") or {}
    multimedia = autor.get("multimedia") or []

    ok_autor = bool(autor.get("nombres"))
    ok_media = any(item.get("enlace", "").lower().endswith(".pdf") for item in multimedia)
    ok_chunks = len(chunks) >= pdf["n_chunks"]

    print(f"[{'OK' if ok_autor else 'FAIL'}] ficha conserva autor")
    print(f"[{'OK' if ok_media else 'FAIL'}] PDF queda adjunto como multimedia")
    print(f"[{'OK' if ok_chunks else 'FAIL'}] chunks del PDF se conservan en ficha.chunks")
    print(f"    chunks_ficha={len(chunks)}  chunks_pdf_preparado={pdf['n_chunks']}")

    if ok_autor and ok_media and ok_chunks:
        print("\n=== Resultado: 3/3 correcto ===")
        sys.exit(0)

    print("\n=== Resultado: fallo en validación ===")
    sys.exit(1)


if __name__ == "__main__":
    main()
