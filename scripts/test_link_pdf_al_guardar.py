"""
Prueba unitaria: al guardar una ficha con multimedia.doc_id se emite
(DocumentoPDF)-[:REFERENCIA_A]->(Autor|MitoLeyenda|Revista).
"""
from __future__ import annotations

import importlib.util
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _cargar_neo4j_projection_sin_mongo():
    """Carga neo4j_projection evitando src.ingestion.pdf.__init__ (Mongo/bson)."""
    pkg_name = "src.ingestion.pdf"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(ROOT / "src" / "ingestion" / "pdf")]
        sys.modules[pkg_name] = pkg

    mod_name = "src.ingestion.pdf.neo4j_projection"
    if mod_name in sys.modules and hasattr(sys.modules[mod_name], "link_document_to_entity"):
        mod = sys.modules[mod_name]
    else:
        path = ROOT / "src" / "ingestion" / "pdf" / "neo4j_projection.py"
        spec = importlib.util.spec_from_file_location(mod_name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        assert spec.loader is not None
        spec.loader.exec_module(mod)

    mod.persist_document_entity_link = lambda *a, **k: None
    return mod


_cargar_neo4j_projection_sin_mongo()

from src.database.insertor import insertar_ficha  # noqa: E402
from src.ingestion.schemas import (  # noqa: E402
    AutorSchema,
    FichaLiterariaSchema,
    Multimedia,
    MitoLeyendaSchema,
)


class _Result:
    def __init__(self, record=None):
        self._record = record

    def single(self):
        return self._record


class FakeSession:
    def __init__(self, *, documento_existe: bool = True):
        self.calls = []
        self.documento_existe = documento_existe

    def run(self, query, **params):
        self.calls.append((query, params))
        q = " ".join(query.split())
        if "MATCH (d:DocumentoPDF" in q and "RETURN d.doc_id" in q:
            if self.documento_existe:
                return _Result({"id": params.get("doc_id")})
            return _Result(None)
        if "RETURN n.fichaId AS fid" in q:
            return _Result({"fid": params.get("fichaId") or "FID_RESOLVED"})
        return _Result(None)


def _tiene_referencia(session: FakeSession, label: str) -> bool:
    for query, params in session.calls:
        q = " ".join(query.split())
        if "MERGE (d)-[:REFERENCIA_A]->(e)" in q and f"MATCH (e:{label}" in q:
            return True
        if ":REFERENCIA_A" in q and label in q and params.get("doc_id"):
            return True
    return False


def test_autor_con_pdf():
    session = FakeSession()
    doc_id = "PDF_test_autor_abc123"
    ficha = FichaLiterariaSchema(
        autor=AutorSchema(
            nombres="Jean",
            apellidos="Aristeguieta",
            sexo="Femenino",
            genero_principal="Poesía",
            multimedia=[
                Multimedia(
                    enlace=f"/api/documentos/{doc_id}/archivo",
                    tipo="pdf",
                    doc_id=doc_id,
                )
            ],
        )
    )
    ficha_id = insertar_ficha(ficha, session)
    assert ficha_id, "insertar_ficha debe devolver fichaId del autor"
    assert _tiene_referencia(session, "Autor"), "Falta REFERENCIA_A hacia Autor"
    return True


def test_mito_con_pdf_sin_autor():
    session = FakeSession()
    doc_id = "PDF_test_mito_def456"
    ficha = FichaLiterariaSchema(
        autor=None,
        mitos_leyendas=[
            MitoLeyendaSchema(
                titulo="El cocuyo y la zarzamora",
                comunidad_creadora="Pemón",
                idioma_original="español",
                tema_principal="naturaleza",
                multimedia=[
                    Multimedia(
                        enlace=f"/api/documentos/{doc_id}/archivo",
                        tipo="pdf",
                        doc_id=doc_id,
                    )
                ],
            )
        ],
    )
    ficha_id = insertar_ficha(ficha, session)
    assert ficha_id, "insertar_ficha debe devolver fichaId del mito"
    assert _tiene_referencia(session, "MitoLeyenda"), "Falta REFERENCIA_A hacia MitoLeyenda"
    return True


def test_sin_documento_en_neo4j_no_rompe():
    session = FakeSession(documento_existe=False)
    doc_id = "PDF_inexistente"
    ficha = FichaLiterariaSchema(
        autor=AutorSchema(
            nombres="Prueba",
            apellidos="SinDoc",
            sexo="Desconocido",
            genero_principal="Poesía",
            multimedia=[
                Multimedia(
                    enlace=f"/api/documentos/{doc_id}/archivo",
                    tipo="pdf",
                    doc_id=doc_id,
                )
            ],
        )
    )
    ficha_id = insertar_ficha(ficha, session)
    assert ficha_id
    assert not _tiene_referencia(session, "Autor")
    return True


if __name__ == "__main__":
    print("=== Test vínculo PDF al guardar ===\n")
    results = [
        ("autor + PDF", test_autor_con_pdf),
        ("mito + PDF", test_mito_con_pdf_sin_autor),
        ("PDF ausente en Neo4j", test_sin_documento_en_neo4j_no_rompe),
    ]
    failed = 0
    for name, fn in results:
        try:
            ok = fn()
            print(f"[{'OK' if ok else 'FAIL'}] {name}")
            if not ok:
                failed += 1
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] {name}: {exc}")
            failed += 1
    raise SystemExit(failed)
