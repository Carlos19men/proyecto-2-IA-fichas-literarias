"""
Script de validación para /api/preparar-lote.

Verifica:
1. Ficha de autor (.docx)   → tipo="autor", estado="listo"
2. Ficha de mito (.docx)    → tipo="mito",  estado="listo"
3. Ficha de revista (.docx) → tipo="revista", estado="listo"
4. Libro PDF grande          → estado="demasiado_largo" y `n_chunks > 0`

Uso:
    python scripts/validar_preparar_lote.py
"""
import sys
import time
import requests

BASE = "http://localhost:8000"
DICCIONARIO = r"C:\Users\santi\Downloads\Diccionario\Diccionario\Diccionario"
DICCIONARIO2 = r"C:\Users\santi\Downloads\Diccionario\Diccionario"

ARCHIVOS = [
    (f"{DICCIONARIO}\\Montes, Ramón Isidro\\Montes, Ramón Isidro.docx", "autor"),
    (f"{DICCIONARIO2}\\Mitos y leyendas\\Ficha ejemplo de mitos y leyendas.docx", "mito"),
    (f"{DICCIONARIO}\\Revista Horizontes\\Revista Horizontes.docx", "revista"),
    (f"{DICCIONARIO}\\Montes, Ramón Isidro\\Montes, Ensayos poéticos y literarios, libro.pdf", "demasiado_largo"),
]

def main():
    print("=== Validación /api/preparar-lote ===\n")

    # Esperar a que el servidor esté listo
    for intento in range(10):
        try:
            r = requests.get(f"{BASE}/", timeout=3)
            if r.status_code == 200:
                print("✅ Servidor listo\n")
                break
        except Exception:
            pass
        print(f"   Esperando servidor... (intento {intento+1}/10)")
        time.sleep(2)
    else:
        print("❌ El servidor no respondió en 20 segundos. Asegúrate de que esté corriendo.")
        sys.exit(1)

    # Preparar los archivos para el request
    files_param = []
    abiertos = []
    nombres_esperados = []
    for ruta, esperado in ARCHIVOS:
        try:
            f = open(ruta, "rb")
            abiertos.append(f)
            import os
            nombre = os.path.basename(ruta)
            files_param.append(("archivos", (nombre, f, "application/octet-stream")))
            nombres_esperados.append((nombre, esperado))
        except FileNotFoundError:
            print(f"⚠️  Archivo no encontrado: {ruta} — se omite")

    if not files_param:
        print("❌ No se encontró ningún archivo de prueba.")
        sys.exit(1)

    print(f"Enviando {len(files_param)} archivos a /api/preparar-lote...\n")
    try:
        r = requests.post(f"{BASE}/api/preparar-lote", files=files_param, timeout=60)
    except Exception as e:
        print(f"❌ Error al llamar al endpoint: {e}")
        sys.exit(1)
    finally:
        for f in abiertos:
            f.close()

    if r.status_code != 200:
        print(f"❌ HTTP {r.status_code}: {r.text[:300]}")
        sys.exit(1)

    resultados = r.json().get("archivos", [])
    print(f"Respuesta: {len(resultados)} archivos procesados\n")

    ok = 0
    fail = 0
    for i, (nombre_esperado, tipo_esperado) in enumerate(nombres_esperados):
        if i >= len(resultados):
            print(f"❌ Sin resultado para {nombre_esperado}")
            fail += 1
            continue

        res = resultados[i]
        nombre = res.get("nombre", "?")
        estado = res.get("estado", "?")
        tipo = res.get("tipo_detectado", "?")
        clave = res.get("clave_entidad")
        n_chars = res.get("n_caracteres", 0)
        n_chunks = res.get("n_chunks", 0)
        archivo_id = res.get("archivo_id")

        if tipo_esperado == "demasiado_largo":
            esperado_ok = estado == "demasiado_largo" and n_chunks > 0
        else:
            esperado_ok = estado == "listo" and tipo == tipo_esperado

        icono = "✅" if esperado_ok else "❌"
        print(f"{icono} {nombre}")
        print(f"   estado={estado}  tipo={tipo}  clave={clave}")
        print(f"   n_chars={n_chars:,}  n_chunks={n_chunks}  archivo_id={archivo_id is not None}")
        if not esperado_ok:
            if tipo_esperado == "demasiado_largo":
                print("   ESPERADO: estado=demasiado_largo y n_chunks > 0")
            else:
                print(f"   ESPERADO: estado=listo, tipo={tipo_esperado}")
        print()

        if esperado_ok:
            ok += 1
        else:
            fail += 1

    print(f"=== Resultado: {ok}/{ok+fail} correctos ===")
    sys.exit(0 if fail == 0 else 1)

if __name__ == "__main__":
    main()
