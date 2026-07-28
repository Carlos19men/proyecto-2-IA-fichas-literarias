"""Ingesta rápida de carpetas con ficha DOCX + imágenes JPG/PNG vía API."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import requests

API = "http://127.0.0.1:8000"
ROOT = Path(r"C:\Users\santi\Downloads\Diccionario\diccionario V2")

# Carpetas con ficha + imágenes (sin Revista Horizontes ni PDFs pesados)
GROUPS = [
    {
        "folder": "Pirrongeli, Oscar",
        "nombre_autor": "Oscar Pirrongelli Seijas",
        "docx": "Oscar Pirrongelli.docx",
        "images": [
            ("Oscar Pirrongelli, foto.jpg", "autor", None),
            ("Antología de la antigua y la actual poesia guayanesa, portada.jpg", "obra", "Antología de la antigua y la actual poesía guayanesa"),
        ],
    },
    {
        "folder": "Montes, Ramón Isidro",
        "nombre_autor": "Ramón Isidro Montes",
        "docx": "Montes, Ramón Isidro.docx",
        "images": [
            ("Ramón Isidro Montes, imagen.jpg", "autor", None),
            ("Ensayos poéticos y literarios, Montes, portada.jpg", "obra", "Ensayos poéticos y literarios"),
        ],
    },
    {
        "folder": "Teresa Coraspe",
        "nombre_autor": "Teresa Coraspe",
        "docx": "Coraspe, Teresa.docx",
        "images": [
            ("Teresa Coraspe.jpg", "autor", None),
            ("La casa sin puertas, Coraspe, portada.jpg", "obra", "La casa sin puertas"),
            ("Este silencio, siempre, Coraspe, portada.jpg", "obra", "Este silencio, siempre"),
            ("Vértice del círculo, Coraspe, portada.jpg", "obra", "Vértice del círculo"),
            ("Coraspe, Vuelvo con mis huesos, portada.jpg", "obra", "Vuelvo con mis huesos"),
            ("Tanta nada para tanto infierno, Coraspe, portada.jpg", "obra", "Tanta nada para tanto infierno"),
        ],
    },
    {
        "folder": "Mitos y leyendas",
        "nombre_autor": None,
        "docx": "Ficha ejemplo de mitos y leyendas.docx",
        "images": [
            ("Armellada.jpg", "mito", None),
        ],
    },
]


def find_file(folder: Path, name: str) -> Path | None:
    exact = folder / name
    if exact.exists():
        return exact
    # Fallback: match by stem ignoring accents/case issues via listing
    lower = name.lower()
    for p in folder.iterdir():
        if p.is_file() and p.name.lower() == lower:
            return p
    # Partial: startswith first token
    for p in folder.iterdir():
        if p.is_file() and name[:20].lower() in p.name.lower():
            return p
    return None


def upload_image(path: Path) -> dict:
    with path.open("rb") as f:
        r = requests.post(
            f"{API}/api/multimedia/imagenes",
            files={"archivo": (path.name, f, "application/octet-stream")},
            timeout=120,
        )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"upload {path.name}: {r.status_code} {r.text[:300]}")
    return r.json()


def preparar_docx(path: Path) -> str:
    with path.open("rb") as f:
        r = requests.post(
            f"{API}/api/preparar-lote",
            files=[("archivos", (path.name, f, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
            timeout=300,
        )
    if not r.ok:
        raise RuntimeError(f"preparar-lote {path.name}: {r.status_code} {r.text[:300]}")
    data = r.json()
    arch = data["archivos"][0]
    if arch.get("estado") == "error" or not arch.get("archivo_id"):
        raise RuntimeError(f"preparar-lote fallo: {arch}")
    return arch["archivo_id"]


def generar_y_guardar(archivo_id: str, multimedia: list[dict], nombre_autor: str | None) -> dict:
    payload = {
        "archivo_ids": [archivo_id],
        "documento_ids": [],
        "multimedia": multimedia,
        "modelo": "llama3",
    }
    if nombre_autor:
        payload["nombre_autor"] = nombre_autor
    r = requests.post(f"{API}/api/generar-ficha-grupo", json=payload, timeout=600)
    if not r.ok:
        raise RuntimeError(f"generar-ficha: {r.status_code} {r.text[:400]}")
    data = r.json()
    ficha = data.get("ficha")
    if not ficha:
        raise RuntimeError(f"sin ficha: {json.dumps(data)[:400]}")
    g = requests.post(f"{API}/api/guardar-ficha", json={"ficha": ficha}, timeout=300)
    if not g.ok:
        raise RuntimeError(f"guardar: {g.status_code} {g.text[:400]}")
    return g.json()


def main() -> int:
    # Resolve folders by listing (encoding-safe)
    folders = {p.name: p for p in ROOT.iterdir() if p.is_dir()}
    print("Carpetas:", list(folders.keys()))

    results = []
    for spec in GROUPS:
        # Find folder by prefix match
        folder = None
        key = spec["folder"].split(",")[0][:8].lower()
        for name, path in folders.items():
            if key in name.lower() or spec["folder"][:12].lower() in name.lower():
                folder = path
                break
        if not folder:
            print(f"[SKIP] carpeta no encontrada: {spec['folder']}")
            continue

        print(f"\n=== {folder.name} ===")
        docx = find_file(folder, spec["docx"])
        if not docx:
            # any docx
            docs = list(folder.glob("*.docx"))
            docx = docs[0] if docs else None
        if not docx:
            print("[SKIP] sin docx")
            continue

        print(f"  DOCX: {docx.name}")
        archivo_id = preparar_docx(docx)
        print(f"  archivo_id={archivo_id}")

        multimedia = []
        for img_name, destino, titulo in spec["images"]:
            img = find_file(folder, img_name)
            if not img:
                # fuzzy by keywords
                for p in folder.glob("*.jp*g"):
                    if any(tok.lower() in p.name.lower() for tok in img_name.replace(",", " ").split()[:2]):
                        img = p
                        break
            if not img:
                print(f"  [warn] imagen no hallada: {img_name}")
                continue
            print(f"  IMG: {img.name} -> {destino}")
            up = upload_image(img)
            item = {
                "nombre": img.name,
                "tipo": "imagen",
                "media_id": up["media_id"],
                "mime_type": up.get("mime_type"),
                "width": up.get("width"),
                "height": up.get("height"),
                "enlace": up["enlace"],
                "destino": destino,
            }
            if titulo:
                item["titulo_destino"] = titulo
            multimedia.append(item)
            print(f"    media_id={up['media_id'][:24]}...")

        print("  Generando y guardando ficha...")
        t0 = time.time()
        saved = generar_y_guardar(archivo_id, multimedia, spec.get("nombre_autor"))
        print(f"  OK en {time.time()-t0:.1f}s -> {saved}")
        results.append({"folder": folder.name, "saved": saved, "n_img": len(multimedia)})

    print("\n==== RESUMEN ====")
    print(json.dumps(results, ensure_ascii=True, indent=2))
    return 0 if results else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
