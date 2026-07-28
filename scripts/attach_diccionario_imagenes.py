"""Sube imagenes del diccionario V2 y las asocia a entidades ya existentes en Neo4j."""

from __future__ import annotations

import sys
from pathlib import Path

import requests
from neo4j import GraphDatabase

from src.config import Config

API = "http://127.0.0.1:8000"
ROOT = Path(r"C:\Users\santi\Downloads\Diccionario\diccionario V2")

# (subcarpeta_match, archivo_substr, label, fichaId)
# Portadas de libros → Obra; retratos → Autor. No colgar portadas del Autor.
LINKS = [
    ("Pirrongeli", "foto.jpg", "Autor", "AUTOR_OSCAR_PIRRONGELLISEI_6DA29F1B"),
    ("Pirrongeli", "portada.jpg", "Obra", "OBRA_ANTOLOGÍADELAANTIGUA_0A65D267"),
    ("Montes", "imagen.jpg", "Autor", "AUTOR_RAMÓNISIDRO_MONTESCO_11CE88A8"),
    ("Montes", "portada.jpg", "Obra", None),  # se resuelve por título en runtime
    ("Teresa Coraspe", "Teresa Coraspe.jpg", "Autor", "AUTOR_TERESA_CORASPE_C9EC9D7C"),
    ("Teresa Coraspe", "casa sin puertas", "Obra", "OBRA_316AE096"),
    ("Teresa Coraspe", "Vuelvo con mis huesos", "Obra", "OBRA_49CD6609"),
    ("Teresa Coraspe", "Vértice", "Obra", "OBRA_4FEA709E"),
    ("Teresa Coraspe", "Vertice", "Obra", "OBRA_4FEA709E"),
    ("Teresa Coraspe", "silencio", "Obra", None),
    ("Teresa Coraspe", "Tanta nada", "Obra", None),
    ("Mitos", "Armellada.jpg", "MitoLeyenda", "MITO_E9B1DE63"),
]

# Resolución por título cuando fichaId es None
TITLE_RESOLVE = {
    ("Montes", "portada.jpg"): ["montes", "diccionario", "guayana"],
    ("Teresa Coraspe", "silencio"): ["silencio"],
    ("Teresa Coraspe", "Tanta nada"): ["tanta nada"],
}


def upload_image(path: Path) -> dict:
    with path.open("rb") as f:
        r = requests.post(
            f"{API}/api/multimedia/imagenes",
            files={"archivo": (path.name, f, "application/octet-stream")},
            timeout=120,
        )
    r.raise_for_status()
    return r.json()


def attach(session, media: dict, label: str, ficha_id: str, nombre: str) -> None:
    media_id = media["media_id"]
    enlace = media["enlace"]
    ficha_media = f"MEDIA_{media_id}"
    session.run(
        f"""
        MERGE (m:Multimedia {{fichaId: $mf}})
        ON CREATE SET m.enlace = $enlace, m.tipo = 'imagen', m.media_id = $media_id,
                      m.nombre = $nombre, m.mime_type = $mime, m.width = $w, m.height = $h,
                      m.restriccion = 'publico'
        ON MATCH SET m.enlace = $enlace, m.tipo = 'imagen', m.media_id = $media_id,
                     m.nombre = $nombre, m.mime_type = $mime, m.width = $w, m.height = $h
        WITH m
        MATCH (e:{label} {{fichaId: $fid}})
        MERGE (m)-[:ASOCIADA_A]->(e)
        """,
        mf=ficha_media,
        enlace=enlace,
        media_id=media_id,
        nombre=nombre,
        mime=media.get("mime_type"),
        w=media.get("width"),
        h=media.get("height"),
        fid=ficha_id,
    )


def resolve_obra_fid(session, folder_key: str, file_key: str, autor_hint: str | None = None) -> str | None:
    needles = TITLE_RESOLVE.get((folder_key, file_key)) or [file_key.lower()]
    rows = list(
        session.run(
            """
            MATCH (o:Obra)
            OPTIONAL MATCH (a:Autor)-[:ESCRIBIO|COMPILO]->(o)
            RETURN o.fichaId AS fid, o.titulo AS titulo,
                   coalesce(a.nombre_completo, a.apellidos, '') AS autor
            """
        )
    )
    for needle in needles:
        n = needle.lower()
        for r in rows:
            tit = (r["titulo"] or "").lower()
            autor = (r["autor"] or "").lower()
            if n in tit or any(tok in tit for tok in n.split() if len(tok) > 3):
                if autor_hint and autor_hint.lower() not in autor and autor:
                    # prefer matching author when hint given
                    continue
                return r["fid"]
        # second pass without author filter
        for r in rows:
            tit = (r["titulo"] or "").lower()
            if n in tit:
                return r["fid"]
    return None


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    folders = [p for p in ROOT.iterdir() if p.is_dir()]
    drv = GraphDatabase.driver(Config.NEO4J_URI, auth=(Config.NEO4J_USERNAME, Config.NEO4J_PASSWORD))
    done = []
    with drv.session() as session:
        for folder_key, file_key, label, fid in LINKS:
            folder = next((f for f in folders if folder_key.lower() in f.name.lower()), None)
            if not folder:
                print(f"[skip] folder {folder_key}")
                continue
            candidates = [
                p
                for p in folder.iterdir()
                if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"}
                and file_key.lower() in p.name.lower()
            ]
            if not candidates:
                print(f"[skip] file ~{file_key} in {folder.name}")
                continue
            path = candidates[0]
            target_fid = fid
            if not target_fid and label == "Obra":
                hint = "Coraspe" if "Teresa" in folder_key else ("Montes" if "Montes" in folder_key else None)
                target_fid = resolve_obra_fid(session, folder_key, file_key, autor_hint=hint)
                if not target_fid:
                    print(f"[skip] no Obra match for {file_key}")
                    continue
            print(f"UP {path.name} -> {label} {target_fid}")
            media = upload_image(path)
            attach(session, media, label, target_fid, path.name)
            done.append({"file": path.name, "media_id": media["media_id"], "label": label, "fichaId": target_fid})
            print(f"  OK {media['media_id'][:28]}...")
    drv.close()
    print(f"\nAsociadas: {len(done)}")
    for d in done:
        print(" ", d)
    return 0 if done else 1


if __name__ == "__main__":
    raise SystemExit(main())
