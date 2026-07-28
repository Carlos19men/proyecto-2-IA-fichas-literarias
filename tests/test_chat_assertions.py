"""Helpers deterministas para asserts de calidad del chat (CI-safe)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence


def _norm(s: Optional[str]) -> str:
    return (s or "").casefold()


def contiene_alguno(texto: Optional[str], needles: Sequence[str]) -> bool:
    t = _norm(texto)
    if not needles:
        return True
    return any(_norm(n) in t for n in needles if n)


def contiene_todos(texto: Optional[str], needles: Sequence[str]) -> bool:
    t = _norm(texto)
    return all(_norm(n) in t for n in needles if n)


def contiene_prohibido(texto: Optional[str], forbiddens: Sequence[str]) -> bool:
    t = _norm(texto)
    return any(_norm(f) in t for f in forbiddens if f)


def assert_metadata_nombre(
    metadata: Optional[dict],
    *,
    require_contains: Optional[Sequence[str]] = None,
    forbid_contains: Optional[Sequence[str]] = None,
) -> List[str]:
    """Devuelve lista de fallos (vacía = OK)."""
    fallos: List[str] = []
    if require_contains is None and not forbid_contains:
        return fallos

    if require_contains is not None:
        if not metadata or not metadata.get("nombre"):
            fallos.append("metadata.nombre ausente")
            return fallos
        nombre = metadata.get("nombre")
        if not contiene_todos(nombre, require_contains):
            fallos.append(
                f"metadata.nombre={nombre!r} no contiene todos {list(require_contains)}"
            )
        if forbid_contains and contiene_prohibido(nombre, forbid_contains):
            fallos.append(f"metadata.nombre={nombre!r} contiene término prohibido")
        return fallos

    # Solo forbids: si hay metadata, no debe contener prohibidos
    if metadata and metadata.get("nombre") and forbid_contains:
        nombre = metadata.get("nombre")
        if contiene_prohibido(nombre, forbid_contains):
            fallos.append(f"metadata.nombre={nombre!r} contiene término prohibido")
    return fallos


def assert_fuentes(
    fuentes: Optional[List[dict]],
    *,
    require_nombre_contains_any: Optional[Sequence[str]] = None,
    require_tipos_any: Optional[Sequence[str]] = None,
    forbid_nombre_contains: Optional[Sequence[str]] = None,
) -> List[str]:
    fallos: List[str] = []
    fuentes = fuentes or []
    if require_tipos_any:
        tipos = {f.get("tipo") for f in fuentes}
        if not (tipos & set(require_tipos_any)):
            fallos.append(f"fuentes tipos={tipos} sin intersección con {list(require_tipos_any)}")
    if require_nombre_contains_any:
        blob = " ".join(
            str(f.get("nombre") or "") + " " + str(f.get("tipo") or "") for f in fuentes
        )
        if not contiene_alguno(blob, require_nombre_contains_any):
            fallos.append(
                f"fuentes no mencionan ninguno de {list(require_nombre_contains_any)}"
            )
    if forbid_nombre_contains:
        for f in fuentes:
            nombre = f"{f.get('nombre') or ''} {f.get('tipo') or ''}"
            if contiene_prohibido(nombre, forbid_nombre_contains):
                fallos.append(f"fuente ajena: {f.get('tipo')} · {f.get('nombre')!r}")
    return fallos


def assert_imagenes_permitidas(
    imagenes: Optional[List[dict]],
    *,
    allow_entidad_nombre_contains: Optional[Sequence[str]] = None,
    forbid_entidad_nombre_contains: Optional[Sequence[str]] = None,
) -> List[str]:
    """
    Cada imagen debe pertenecer a una entidad cuyo nombre contenga
    algún allow (si se define). Ninguna puede contener forbid.
    """
    fallos: List[str] = []
    for img in imagenes or []:
        nombre = img.get("entidad_nombre") or ""
        if forbid_entidad_nombre_contains and contiene_prohibido(
            nombre, forbid_entidad_nombre_contains
        ):
            fallos.append(f"imagen entidad ajena: {nombre!r}")
            continue
        if allow_entidad_nombre_contains:
            if not contiene_alguno(nombre, allow_entidad_nombre_contains):
                fallos.append(
                    f"imagen entidad no permitida: {nombre!r} "
                    f"(esperado alguno de {list(allow_entidad_nombre_contains)})"
                )
    return fallos


def evaluar_caso_quality_gate(case: Dict[str, Any], resp: Dict[str, Any]) -> Dict[str, Any]:
    """
    Evalúa un caso del fixture golden_chat_quality_gate contra una respuesta /api/chat.
    No depende del texto LLM variable más allá de contains/forbid opcionales.
    """
    fallos: List[str] = []
    meta = resp.get("metadata")
    fallos.extend(
        assert_metadata_nombre(
            meta,
            require_contains=case.get("require_metadata_nombre_contains"),
            forbid_contains=case.get("forbid_metadata_nombre_contains"),
        )
    )
    fallos.extend(
        assert_fuentes(
            resp.get("fuentes"),
            require_nombre_contains_any=case.get("require_fuente_nombre_contains_any"),
            require_tipos_any=case.get("require_fuente_tipos_any"),
            forbid_nombre_contains=case.get("forbid_fuente_nombre_contains"),
        )
    )
    img_cfg = case.get("imagenes") or {}
    fallos.extend(
        assert_imagenes_permitidas(
            resp.get("imagenes_relacionadas"),
            allow_entidad_nombre_contains=img_cfg.get("allow_entidad_nombre_contains"),
            forbid_entidad_nombre_contains=img_cfg.get("forbid_entidad_nombre_contains"),
        )
    )

    texto = resp.get("respuesta_texto") or ""
    req_any = case.get("require_respuesta_contains_any") or []
    if req_any and not contiene_alguno(texto, req_any):
        fallos.append(f"respuesta no menciona ninguno de {list(req_any)}")
    forbid_txt = case.get("forbid_respuesta_contains") or []
    if forbid_txt and contiene_prohibido(texto, forbid_txt):
        fallos.append("respuesta contiene término prohibido")

    return {
        "id": case.get("id"),
        "ok": len(fallos) == 0,
        "fallos": fallos,
        "metadata_nombre": (meta or {}).get("nombre") if meta else None,
        "n_fuentes": len(resp.get("fuentes") or []),
        "n_imagenes": len(resp.get("imagenes_relacionadas") or []),
    }
