"""
Validación E2E PRO-31: cerrar flujo de ingesta PDF → ficha → grafo → chat.

Recorrido:
  1. Subir ficha (.md/.txt) + PDF
  2. Esperar indexación del PDF (worker)
  3. Generar ficha de grupo
  4. Guardar ficha
  5. Verificar en Neo4j: (DocumentoPDF)-[:REFERENCIA_A]->(Autor)
  6. Preguntar por chat y comprobar que menciona al autor

Requisitos:
  - docker compose up (neo4j, mongodb, api, pdf-worker) o stack local equivalente
  - Ollama con embedding + modelo de chat
  - python -m src.database.init_db (si el grafo está vacío)

Uso:
  python scripts/validar_pro31_e2e.py
  python scripts/validar_pro31_e2e.py --api-url http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

AUTOR_NOMBRE = "Pro31 Validacion"
AUTOR_APELLIDO = "Guayana"
TEXTO_FICHA = f"""Autor: {AUTOR_NOMBRE} {AUTOR_APELLIDO}

Nombres: {AUTOR_NOMBRE}
Apellidos: {AUTOR_APELLIDO}
Sexo: Masculino
Fecha de nacimiento: 1950
Lugar de nacimiento: Ciudad Bolivar, Bolivar, Venezuela

Actividad relevante que haya realizado el autor: Poeta de prueba para validar el enlace PDF-ficha en PRO-31.

Tematica principal desarrollada en su obra: Orinoco, paisaje guayanes y memoria regional.

Genero principal cultivado: Poesia

Titulo: Versos del Caroni
Genero: Poesia
Fecha de publicacion: 1980
Lugar de publicacion: Ciudad Bolivar
Editorial: Imprenta del Estado Bolivar
Idioma original: Espanol
"""


def _pdf_bytes(texto: str) -> bytes:
    """PDF mínimo con capa de texto (sin dependencias externas)."""
    # Escapar paréntesis para el stream PDF
    safe = texto.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 50 750 Td ({safe}) Tj ET".encode("latin-1", errors="replace")
    objects = []
    objects.append(b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n")
    objects.append(b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n")
    objects.append(
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n"
    )
    objects.append(
        f"4 0 obj<< /Length {len(stream)} >>stream\n".encode("ascii")
        + stream
        + b"\nendstream\nendobj\n"
    )
    objects.append(b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n")

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def http_json(method: str, url: str, payload: dict | None = None, timeout: int = 300) -> dict:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def http_multipart(url: str, files: list[tuple[str, str, bytes, str]], timeout: int = 120) -> dict:
    boundary = "----Pro31Boundary7MA4YWxkTrZu0gW"
    body = bytearray()
    for field, filename, content, content_type in files:
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'.encode()
        )
        body.extend(f"Content-Type: {content_type}\r\n\r\n".encode())
        body.extend(content)
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        url,
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def esperar_api(api: str, intentos: int = 20) -> None:
    for _ in range(intentos):
        try:
            with urllib.request.urlopen(f"{api}/", timeout=3) as resp:
                if resp.status == 200:
                    return
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError(f"API no responde en {api}")


def esperar_pdf(api: str, doc_id: str, job_id: str | None, timeout_s: int = 180) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if job_id:
            try:
                job = http_json("GET", f"{api}/api/ingestas/{job_id}", timeout=30)
                status = (job.get("status") or job.get("estado") or "").lower()
                if status in {"completed", "completado", "done", "listo"}:
                    return http_json("GET", f"{api}/api/documentos/{doc_id}", timeout=30)
                if status in {"failed", "error", "fallido"}:
                    raise RuntimeError(f"Job PDF falló: {json.dumps(job, ensure_ascii=False)}")
            except urllib.error.HTTPError:
                pass
        doc = http_json("GET", f"{api}/api/documentos/{doc_id}", timeout=30)
        status = (doc.get("status") or doc.get("estado") or "").lower()
        if status in {"completed", "completado", "done", "listo"}:
            return doc
        if status in {"failed", "error", "fallido"}:
            raise RuntimeError(f"Documento PDF falló: {json.dumps(doc, ensure_ascii=False)}")
        time.sleep(3)
    raise TimeoutError(f"Timeout esperando indexación de {doc_id}")


def verificar_neo4j(doc_id: str, autor_ficha_id: str) -> dict:
    from src.database.connection import db

    if not db.driver:
        raise RuntimeError("Neo4j driver no disponible (revisa .env y docker compose)")
    with db.driver.session() as session:
        rec = session.run(
            """
            MATCH (d:DocumentoPDF {doc_id: $doc_id})-[r:REFERENCIA_A]->(a:Autor {fichaId: $fid})
            OPTIONAL MATCH (m:Multimedia)-[:REPRESENTA]->(d)
            OPTIONAL MATCH (m)-[:ASOCIADA_A]->(a)
            RETURN
              count(r) AS refs,
              count(m) AS media,
              d.entity_label AS entity_label,
              d.entity_ficha_id AS entity_ficha_id,
              a.nombres AS nombres,
              a.apellidos AS apellidos
            """,
            doc_id=doc_id,
            fid=autor_ficha_id,
        ).single()
        return dict(rec) if rec else {}


def main() -> int:
    parser = argparse.ArgumentParser(description="E2E PRO-31: PDF ↔ ficha ↔ chat")
    parser.add_argument("--api-url", default=os.getenv("API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--skip-chat", action="store_true", help="Omitir verificación por chat")
    args = parser.parse_args()
    api = args.api_url.rstrip("/")

    evidencia: dict = {"api": api, "pasos": []}

    print(f"[0] Esperando API en {api} ...")
    esperar_api(api)
    evidencia["pasos"].append({"paso": "api_ok", "ok": True})

    print("[1] Subir ficha + PDF (preparar-lote) ...")
    pdf = _pdf_bytes(
        f"{AUTOR_NOMBRE} {AUTOR_APELLIDO}. Poesia del Orinoco. Versos del Caroni. PRO-31."
    )
    lote = http_multipart(
        f"{api}/api/preparar-lote",
        [
            (
                "archivos",
                "pro31_autor.md",
                TEXTO_FICHA.encode("utf-8"),
                "text/markdown",
            ),
            (
                "archivos",
                "pro31_libro.pdf",
                pdf,
                "application/pdf",
            ),
        ],
    )
    archivos = lote.get("archivos") or lote.get("resultados") or []
    if len(archivos) < 2:
        raise RuntimeError(f"preparar-lote inesperado: {lote}")

    md = next((a for a in archivos if str(a.get("nombre", "")).endswith(".md")), None)
    pdf_meta = next((a for a in archivos if str(a.get("nombre", "")).endswith(".pdf")), None)
    if not md or not pdf_meta:
        raise RuntimeError(f"No se encontraron md/pdf en lote: {archivos}")

    doc_id = pdf_meta.get("doc_id")
    job_id = pdf_meta.get("job_id")
    archivo_id = md.get("archivo_id") or md.get("id")
    if not doc_id:
        raise RuntimeError(f"PDF sin doc_id: {pdf_meta}")
    print(f"   -> doc_id={doc_id} job_id={job_id} archivo_id={archivo_id}")
    evidencia["doc_id"] = doc_id
    evidencia["pasos"].append({"paso": "subir", "ok": True, "doc_id": doc_id})

    print("[2] Esperar indexación PDF ...")
    doc = esperar_pdf(api, doc_id, job_id)
    print(f"   -> estado={doc.get('status') or doc.get('estado')}")
    evidencia["pasos"].append({"paso": "indexar_pdf", "ok": True, "doc": {
        "status": doc.get("status") or doc.get("estado"),
        "n_chunks": doc.get("n_chunks"),
    }})

    print("[3] Generar ficha de grupo ...")
    payload_gen = {
        "archivo_ids": [archivo_id] if archivo_id else [],
        "documento_ids": [doc_id],
        "modelo": os.getenv("OLLAMA_MODEL", "llama3"),
    }
    gen = http_json("POST", f"{api}/api/generar-ficha-grupo", payload_gen, timeout=600)
    ficha = gen.get("ficha") or gen
    autor = (ficha.get("autor") or {})
    print(f"   -> autor={autor.get('nombres')} {autor.get('apellidos')}")
    multimedia = autor.get("multimedia") or []
    docs_en_media = [m.get("doc_id") for m in multimedia if m.get("doc_id")]
    print(f"   -> multimedia.doc_id={docs_en_media}")
    evidencia["pasos"].append({
        "paso": "generar",
        "ok": bool(autor.get("nombres")),
        "multimedia_doc_ids": docs_en_media,
    })

    print("[4] Guardar ficha (×2 para idempotencia) ...")
    guardado = http_json("POST", f"{api}/api/guardar-ficha", {"ficha": ficha}, timeout=300)
    ficha_id = guardado.get("fichaId")
    print(f"   -> {json.dumps(guardado, ensure_ascii=False)}")
    if not ficha_id:
        raise RuntimeError("guardar-ficha no devolvió fichaId")
    guardado2 = http_json("POST", f"{api}/api/guardar-ficha", {"ficha": ficha}, timeout=300)
    if guardado2.get("fichaId") != ficha_id:
        raise RuntimeError("segunda guarda devolvió fichaId distinto (no idempotente)")
    evidencia["fichaId"] = ficha_id
    evidencia["pasos"].append({"paso": "guardar", "ok": True, "fichaId": ficha_id, "doble": True})

    print("[5] Verificar vínculo en Neo4j ...")
    neo = verificar_neo4j(doc_id, ficha_id)
    refs = int(neo.get("refs") or 0)
    print(f"   -> {json.dumps(neo, ensure_ascii=False)}")
    if refs < 1:
        raise RuntimeError("No existe (DocumentoPDF)-[:REFERENCIA_A]->(Autor) tras guardar")
    if refs > 1:
        raise RuntimeError(f"REFERENCIA_A duplicada tras doble guardado: refs={refs}")
    evidencia["pasos"].append({"paso": "neo4j_referencia_a", "ok": True, "detalle": neo})

    if not args.skip_chat:
        print("[6] Preguntar por chat ...")
        pregunta = f"¿Quién es {AUTOR_NOMBRE} {AUTOR_APELLIDO}?"
        chat = http_json(
            "POST",
            f"{api}/api/chat",
            {"query": pregunta, "history": []},
            timeout=300,
        )
        respuesta = (chat.get("respuesta_texto") or chat.get("respuesta") or "").lower()
        menciona = AUTOR_APELLIDO.lower() in respuesta or AUTOR_NOMBRE.lower() in respuesta
        fuentes = chat.get("fuentes") or []
        fuente_doc = any(
            (f.get("doc_id") == doc_id) and (f.get("tipo") in {"Chunk", "DocumentoPDF"})
            for f in fuentes
        )
        print(f"   -> menciona_autor={menciona} | fuentes={len(fuentes)} | fuente_doc={fuente_doc}")
        print(f"   -> respuesta[:400]={respuesta[:400]!r}")
        evidencia["pasos"].append({
            "paso": "chat",
            "ok": menciona,
            "pregunta": pregunta,
            "respuesta_preview": respuesta[:400],
            "n_fuentes": len(fuentes),
            "fuente_doc": fuente_doc,
        })
        if not menciona:
            raise RuntimeError("El chat no mencionó al autor de la ficha recién guardada")
        # Soft-check: preferimos fuentes del PDF; no falla el E2E si el LLM prioriza ficha
        if not fuente_doc:
            print("   AVISO: chat sin fuente Chunk/DocumentoPDF del doc_id (revisar RRF/indexación)")

    out_dir = ROOT / "docs" / "evidencia"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_path = out_dir / f"pro31-e2e-{stamp}.json"
    evidencia["ok"] = True
    out_path.write_text(json.dumps(evidencia, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nOK PRO-31. Evidencia: {out_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
