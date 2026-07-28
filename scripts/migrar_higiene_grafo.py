"""
Diagnóstico y migración auditable del grafo literario (calidad chat).

Corrige:
- Autores duplicados (p. ej. Teresa Coraspe)
- Atribución Antología → compilador (COMPILO) hacia Pirrongelli / autor_antologia
- Portadas multimedia colgadas erróneamente del Autor (mover a Obra)
- Multimedia con múltiples destinos inconsistentes

Uso:
  python scripts/migrar_higiene_grafo.py --dry-run
  python scripts/migrar_higiene_grafo.py --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from neo4j import GraphDatabase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import Config  # noqa: E402

SNAPSHOT_DIR = ROOT / "scripts" / "snapshots"


def _nombre_autor(a: dict) -> str:
    return (
        a.get("nombre_completo")
        or f"{a.get('nombres', '')} {a.get('apellidos', '')}".strip()
        or a.get("fichaId")
        or ""
    )


def snapshot_estado(session) -> dict:
    autores = [
        dict(r)
        for r in session.run(
            """
            MATCH (a:Autor)
            OPTIONAL MATCH (a)-[:ESCRIBIO]->(o:Obra)
            OPTIONAL MATCH (a)-[:COMPILO]->(x)
            OPTIONAL MATCH (m:Multimedia)-[:ASOCIADA_A]->(a)
            RETURN a.fichaId AS fichaId,
                   coalesce(a.nombre_completo, a.nombres + ' ' + coalesce(a.apellidos,'')) AS nombre,
                   count(DISTINCT o) AS n_obras,
                   count(DISTINCT x) AS n_compilo,
                   count(DISTINCT m) AS n_media,
                   size(coalesce(a.text, '')) + size(coalesce(a.actividad_relevante, '')) AS completitud
            ORDER BY nombre
            """
        )
    ]
    obras = [
        dict(r)
        for r in session.run(
            """
            MATCH (o:Obra)
            OPTIONAL MATCH (a:Autor)-[:ESCRIBIO]->(o)
            OPTIONAL MATCH (c:Autor)-[:COMPILO]->(o)
            RETURN o.fichaId AS fichaId, o.titulo AS titulo,
                   collect(DISTINCT a.fichaId) AS autores_escribio,
                   collect(DISTINCT c.fichaId) AS autores_compilo
            ORDER BY titulo
            """
        )
    ]
    antologias = [
        dict(r)
        for r in session.run(
            """
            MATCH (an:Antologia)
            OPTIONAL MATCH (a:Autor)-[:COMPILO]->(an)
            RETURN an.fichaId AS fichaId, an.titulo AS titulo,
                   an.autor_antologia AS autor_campo,
                   collect(DISTINCT a.fichaId) AS compiladores
            """
        )
    ]
    mitos = [
        dict(r)
        for r in session.run(
            """
            MATCH (ml:MitoLeyenda)
            OPTIONAL MATCH (m:Multimedia)-[:ASOCIADA_A]->(ml)
            RETURN ml.fichaId AS fichaId, ml.titulo AS titulo,
                   count(m) AS n_media
            ORDER BY titulo
            """
        )
    ]
    media_multi = [
        dict(r)
        for r in session.run(
            """
            MATCH (m:Multimedia)-[:ASOCIADA_A]->(e)
            WITH m, collect(DISTINCT labels(e)[0] + ':' + coalesce(e.fichaId, '')) AS destinos
            WHERE size(destinos) > 1
            RETURN m.fichaId AS fichaId, m.nombre AS nombre, m.media_id AS media_id, destinos
            """
        )
    ]
    portadas_en_autor = [
        dict(r)
        for r in session.run(
            """
            MATCH (m:Multimedia)-[:ASOCIADA_A]->(a:Autor)
            WHERE toLower(coalesce(m.nombre, '')) CONTAINS 'portada'
               OR toLower(coalesce(m.nombre, '')) CONTAINS 'silencio'
               OR toLower(coalesce(m.nombre, '')) CONTAINS 'tanta'
            OPTIONAL MATCH (a)-[:ESCRIBIO|COMPILO]->(o:Obra)
            RETURN m.fichaId AS media_ficha, m.nombre AS media_nombre,
                   a.fichaId AS autor_id,
                   coalesce(a.nombre_completo, a.apellidos) AS autor_nombre,
                   collect(DISTINCT {fid: o.fichaId, titulo: o.titulo}) AS obras
            """
        )
    ]
    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "autores": autores,
        "obras": obras,
        "antologias": antologias,
        "mitos": mitos,
        "media_multi_destino": media_multi,
        "portadas_en_autor": portadas_en_autor,
    }


def _score_completitud(row: dict) -> int:
    return int(row.get("completitud") or 0) + 10 * int(row.get("n_obras") or 0) + 5 * int(row.get("n_media") or 0)


def plan_duplicados_autor(autores: list[dict], needle: str) -> list[dict]:
    """Agrupa autores cuyo nombre contiene needle; canónico = más completo."""
    grupo = [a for a in autores if needle.lower() in (a.get("nombre") or "").lower()]
    if len(grupo) < 2:
        return []
    grupo_sorted = sorted(grupo, key=_score_completitud, reverse=True)
    canon = grupo_sorted[0]
    return [
        {
            "accion": "merge_autor_duplicado",
            "canonico": canon["fichaId"],
            "canonico_nombre": canon["nombre"],
            "duplicado": d["fichaId"],
            "duplicado_nombre": d["nombre"],
        }
        for d in grupo_sorted[1:]
    ]


def aplicar_merge_autor(session, canon_id: str, dup_id: str) -> dict:
    """Mueve relaciones del duplicado al canónico y elimina el duplicado."""
    stats = session.run(
        """
        MATCH (canon:Autor {fichaId: $canon})
        MATCH (dup:Autor {fichaId: $dup})
        // TIENE_OBRAS (legado) → ESCRIBIO canónico
        OPTIONAL MATCH (dup)-[r0:TIENE_OBRAS]->(o0:Obra)
        FOREACH (_ IN CASE WHEN o0 IS NULL THEN [] ELSE [1] END |
          MERGE (canon)-[:ESCRIBIO]->(o0)
          DELETE r0
        )
        WITH canon, dup
        OPTIONAL MATCH (dup)-[r:ESCRIBIO]->(o:Obra)
        FOREACH (_ IN CASE WHEN o IS NULL THEN [] ELSE [1] END |
          MERGE (canon)-[:ESCRIBIO]->(o)
          DELETE r
        )
        WITH canon, dup
        OPTIONAL MATCH (dup)-[r2:COMPILO]->(x)
        FOREACH (_ IN CASE WHEN x IS NULL THEN [] ELSE [1] END |
          MERGE (canon)-[:COMPILO]->(x)
          DELETE r2
        )
        WITH canon, dup
        OPTIONAL MATCH (dup)-[r3:PERTENECE_A]->(ag)
        FOREACH (_ IN CASE WHEN ag IS NULL THEN [] ELSE [1] END |
          MERGE (canon)-[:PERTENECE_A]->(ag)
          DELETE r3
        )
        WITH canon, dup
        OPTIONAL MATCH (dup)-[r4:RELACIONADO_CON]->(ml)
        FOREACH (_ IN CASE WHEN ml IS NULL THEN [] ELSE [1] END |
          MERGE (canon)-[:RELACIONADO_CON]->(ml)
          DELETE r4
        )
        WITH canon, dup
        OPTIONAL MATCH (dup)-[r5:TIENE_CHUNK]->(c:Chunk)
        FOREACH (_ IN CASE WHEN c IS NULL THEN [] ELSE [1] END |
          MERGE (canon)-[:TIENE_CHUNK]->(c)
          DELETE r5
        )
        WITH canon, dup
        OPTIONAL MATCH (m:Multimedia)-[rm:ASOCIADA_A]->(dup)
        FOREACH (_ IN CASE WHEN m IS NULL THEN [] ELSE [1] END |
          MERGE (m)-[:ASOCIADA_A]->(canon)
          DELETE rm
        )
        WITH canon, dup
        OPTIONAL MATCH (d:DocumentoPDF)-[rd:REFERENCIA_A]->(dup)
        FOREACH (_ IN CASE WHEN d IS NULL THEN [] ELSE [1] END |
          MERGE (d)-[:REFERENCIA_A]->(canon)
          DELETE rd
        )
        WITH dup
        DETACH DELETE dup
        RETURN count(*) AS done
        """,
        canon=canon_id,
        dup=dup_id,
    ).single()
    return {"merged": dup_id, "into": canon_id, "done": stats["done"] if stats else 0}


def normalizar_tiene_obras(session) -> dict:
    """Convierte cualquier TIENE_OBRAS restante en ESCRIBIO."""
    rec = session.run(
        """
        MATCH (a:Autor)-[r:TIENE_OBRAS]->(o:Obra)
        MERGE (a)-[:ESCRIBIO]->(o)
        DELETE r
        RETURN count(*) AS n
        """
    ).single()
    return {"tiene_obras_a_escribio": rec["n"] if rec else 0}


def limpiar_mitos_duplicados_de_obras(session) -> dict:
    """
    Elimina MitoLeyenda cuyo título coincide con una Obra (ficha mal tipada).
    Conserva mitos reales (p. ej. Serpiente).
    """
    rec = session.run(
        """
        MATCH (ml:MitoLeyenda)
        MATCH (o:Obra)
        WHERE toLower(ml.titulo) = toLower(o.titulo)
        WITH ml
        DETACH DELETE ml
        RETURN count(*) AS n
        """
    ).single()
    return {"mitos_obra_eliminados": rec["n"] if rec else 0}


def desvincular_mito_autor_ajeno(session, mito_substr: str, autor_forbid_substr: str) -> dict:
    rec = session.run(
        """
        MATCH (a:Autor)-[r:RELACIONADO_CON]->(ml:MitoLeyenda)
        WHERE toLower(ml.titulo) CONTAINS toLower($mito)
          AND toLower(coalesce(a.nombre_completo, a.apellidos, '')) CONTAINS toLower($forbid)
        DELETE r
        RETURN count(*) AS n
        """,
        mito=mito_substr,
        forbid=autor_forbid_substr,
    ).single()
    return {"rels_quitadas": rec["n"] if rec else 0}


def crear_obra_desde_portada_si_falta(session, media_nombre: str, autor_id: str) -> dict | None:
    """Si la portada nombra una obra inexistente, crea Obra mínima y ESCRIBIO."""
    nombre = media_nombre or ""
    # "Tanta nada para tanto infierno, Coraspe, portada.jpg"
    titulo = nombre.split(",")[0].strip()
    if not titulo or len(titulo) < 4:
        return None
    existing = session.run(
        """
        MATCH (o:Obra)
        WHERE toLower(o.titulo) = toLower($t)
           OR toLower(o.titulo) CONTAINS toLower($t)
           OR toLower($t) CONTAINS toLower(o.titulo)
        RETURN o.fichaId AS fid LIMIT 1
        """,
        t=titulo,
    ).single()
    if existing and existing["fid"]:
        return {"obra_id": existing["fid"], "created": False, "titulo": titulo}
    # generar id simple
    import hashlib
    slug = "".join(c for c in titulo.upper() if c.isalnum())[:24] or "OBRA"
    digest = hashlib.sha1(titulo.encode("utf-8")).hexdigest()[:8].upper()
    fid = f"OBRA_{slug}_{digest}"
    session.run(
        """
        MERGE (o:Obra {fichaId: $fid})
        ON CREATE SET o.titulo = $titulo
        WITH o
        MATCH (a:Autor {fichaId: $aid})
        MERGE (a)-[:ESCRIBIO]->(o)
        """,
        fid=fid,
        titulo=titulo,
        aid=autor_id,
    )
    return {"obra_id": fid, "created": True, "titulo": titulo}


def plan_antologia_compilo(session) -> list[dict]:
    acciones = []
    # Obra con "antolog" en título → COMPILO desde autor_campo o Pirrongelli por nombre
    rows = list(
        session.run(
            """
            MATCH (o:Obra)
            WHERE toLower(o.titulo) CONTAINS 'antolog'
            OPTIONAL MATCH (a:Autor)-[:ESCRIBIO]->(o)
            OPTIONAL MATCH (c:Autor)-[:COMPILO]->(o)
            OPTIONAL MATCH (an:Antologia)
            WHERE toLower(an.titulo) CONTAINS 'antolog'
            RETURN o.fichaId AS obra_id, o.titulo AS titulo,
                   collect(DISTINCT a.fichaId) AS escribio,
                   collect(DISTINCT c.fichaId) AS compilo,
                   collect(DISTINCT an.fichaId) AS antologia_ids,
                   collect(DISTINCT an.autor_antologia) AS autores_campo
            """
        )
    )
    for r in rows:
        acciones.append({
            "accion": "asegurar_compilo_antologia_obra",
            "obra_id": r["obra_id"],
            "titulo": r["titulo"],
            "escribio": r["escribio"],
            "compilo": r["compilo"],
            "antologia_ids": r["antologia_ids"],
            "autores_campo": r["autores_campo"],
        })
    return acciones


def aplicar_compilo_antologia(session, plan_item: dict) -> dict:
    obra_id = plan_item["obra_id"]
    # Preferir autor cuyo nombre contenga pirrongelli; si no, el de ESCRIBIO; si no, match por autor_campo
    rec = session.run(
        """
        MATCH (o:Obra {fichaId: $oid})
        OPTIONAL MATCH (a:Autor)
        WHERE toLower(coalesce(a.nombre_completo, a.apellidos, '')) CONTAINS 'pirrongelli'
           OR toLower(coalesce(a.apellidos, '')) CONTAINS 'pirrongelli'
        WITH o, a LIMIT 1
        OPTIONAL MATCH (a2:Autor)-[:ESCRIBIO]->(o)
        WITH o, coalesce(a, a2) AS compilador
        FOREACH (_ IN CASE WHEN compilador IS NULL THEN [] ELSE [1] END |
          MERGE (compilador)-[:COMPILO]->(o)
        )
        WITH o, compilador
        OPTIONAL MATCH (an:Antologia)
        WHERE toLower(an.titulo) CONTAINS 'antolog'
        FOREACH (_ IN CASE WHEN an IS NULL OR compilador IS NULL THEN [] ELSE [1] END |
          MERGE (compilador)-[:COMPILO]->(an)
          SET an.autor_antologia = coalesce(an.autor_antologia,
                compilador.nombre_completo,
                compilador.nombres + ' ' + coalesce(compilador.apellidos, ''))
        )
        // Si Jean u otro tiene ESCRIBIO erróneo hacia la antología y el compilador es otro, quitar ESCRIBIO ajeno
        WITH o, compilador
        OPTIONAL MATCH (ajeno:Autor)-[r:ESCRIBIO]->(o)
        WHERE compilador IS NOT NULL AND ajeno.fichaId <> compilador.fichaId
          AND toLower(o.titulo) CONTAINS 'antolog'
        DELETE r
        RETURN compilador.fichaId AS compilador_id,
               coalesce(compilador.nombre_completo, compilador.apellidos) AS nombre
        """,
        oid=obra_id,
    ).single()
    return {
        "obra_id": obra_id,
        "compilador_id": rec["compilador_id"] if rec else None,
        "compilador_nombre": rec["nombre"] if rec else None,
    }


def plan_mover_portadas(session, portadas: list[dict]) -> list[dict]:
    acciones = []
    obras_all = [
        dict(r)
        for r in session.run(
            "MATCH (o:Obra) RETURN o.fichaId AS fid, o.titulo AS titulo"
        )
    ]
    for p in portadas:
        media_n = (p.get("media_nombre") or "").lower()
        # Quitar sufijos típicos del diccionario
        for junk in [", coraspe, portada.jpg", ", montes, portada.jpg", ", portada.jpg", ".jpg", ".jpeg", ".png"]:
            media_n = media_n.replace(junk, " ")
        media_n = " ".join(media_n.split())
        destino = None
        # 1) match global por título
        for o in obras_all:
            tit = (o.get("titulo") or "").lower()
            if not tit:
                continue
            if tit in media_n or media_n in tit:
                destino = o["fid"]
                break
            # overlap de tokens significativos
            t_toks = {t for t in tit.split() if len(t) > 3}
            m_toks = {t for t in media_n.split() if len(t) > 3}
            if t_toks and m_toks and len(t_toks & m_toks) >= max(1, min(2, len(t_toks))):
                destino = o["fid"]
                break
        # 2) obras del autor
        if not destino:
            obras = [o for o in (p.get("obras") or []) if o.get("fid")]
            for o in obras:
                tit = (o.get("titulo") or "").lower()
                if any(tok in tit for tok in media_n.split() if len(tok) > 3):
                    destino = o["fid"]
                    break
            if not destino and len(obras) == 1:
                destino = obras[0]["fid"]
        if destino:
            acciones.append({
                "accion": "mover_portada_autor_a_obra",
                "media_ficha": p["media_ficha"],
                "media_nombre": p["media_nombre"],
                "desde_autor": p["autor_id"],
                "hacia_obra": destino,
            })
        else:
            acciones.append({
                "accion": "revisar_portada_sin_obra",
                "media_ficha": p["media_ficha"],
                "media_nombre": p["media_nombre"],
                "autor_id": p["autor_id"],
                "obras": p.get("obras") or [],
                "nota": "Sin Obra homónima; se deja en Autor hasta crear la obra",
            })
    return acciones


def aplicar_mover_portada(session, item: dict) -> dict:
    session.run(
        """
        MATCH (m:Multimedia {fichaId: $mf})-[r:ASOCIADA_A]->(a:Autor {fichaId: $autor})
        MATCH (o:Obra {fichaId: $obra})
        MERGE (m)-[:ASOCIADA_A]->(o)
        DELETE r
        """,
        mf=item["media_ficha"],
        autor=item["desde_autor"],
        obra=item["hacia_obra"],
    )
    return {"moved": item["media_ficha"], "to": item["hacia_obra"]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    apply = bool(args.apply)
    dry = not apply

    drv = GraphDatabase.driver(
        Config.NEO4J_URI, auth=(Config.NEO4J_USERNAME, Config.NEO4J_PASSWORD)
    )
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    snap_path = SNAPSHOT_DIR / f"higiene_grafo_{stamp}.json"

    with drv.session() as session:
        snap = snapshot_estado(session)
        plan: list[dict] = []
        plan.extend(plan_duplicados_autor(snap["autores"], "Coraspe"))
        plan.extend(plan_duplicados_autor(snap["autores"], "Teresa"))
        # dedupe plan by duplicado id
        seen = set()
        plan2 = []
        for p in plan:
            key = (p.get("accion"), p.get("duplicado"))
            if key in seen:
                continue
            seen.add(key)
            plan2.append(p)
        plan = plan2
        plan.extend(plan_antologia_compilo(session))
        plan.extend(plan_mover_portadas(session, snap["portadas_en_autor"]))

        resultados = []
        if apply:
            # 0) higiene estructural previa
            resultados.append(normalizar_tiene_obras(session))
            resultados.append(limpiar_mitos_duplicados_de_obras(session))
            resultados.append(desvincular_mito_autor_ajeno(session, "serpiente", "aristeguieta"))
            # Crear obras faltantes desde portadas antes de mover
            for p in snap["portadas_en_autor"]:
                mn = p.get("media_nombre") or ""
                if any(k in mn.lower() for k in ("silencio", "tanta", "ensayos")):
                    created = crear_obra_desde_portada_si_falta(session, mn, p["autor_id"])
                    if created:
                        resultados.append({"accion": "obra_desde_portada", **created})
            # refrescar plan de portadas tras crear obras
            snap_mid = snapshot_estado(session)
            plan = [p for p in plan if p.get("accion") != "revisar_portada_sin_obra"
                    and p.get("accion") != "mover_portada_autor_a_obra"]
            plan.extend(plan_mover_portadas(session, snap_mid["portadas_en_autor"]))

            for item in plan:
                acc = item["accion"]
                if acc == "merge_autor_duplicado":
                    resultados.append(aplicar_merge_autor(session, item["canonico"], item["duplicado"]))
                elif acc == "asegurar_compilo_antologia_obra":
                    resultados.append(aplicar_compilo_antologia(session, item))
                elif acc == "mover_portada_autor_a_obra":
                    resultados.append(aplicar_mover_portada(session, item))
            # post: por si el merge dejó TIENE_OBRAS
            resultados.append(normalizar_tiene_obras(session))
            snap_after = snapshot_estado(session)
        else:
            snap_after = None

    out = {
        "mode": "apply" if apply else "dry-run",
        "snapshot_before": snap,
        "plan": plan,
        "resultados": resultados,
        "snapshot_after": snap_after,
    }
    snap_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"mode": out["mode"], "plan_n": len(plan), "snapshot": str(snap_path)}, indent=2))
    for p in plan:
        print("-", p.get("accion"), {k: v for k, v in p.items() if k != "accion"})
    drv.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
