"""
Prueba del routing de chunks en `insertar_ficha` cuando no hay autor.

Valida que:
- una ficha de revista sin autor inserte la revista y vincule chunks a `Revista`;
- una ficha de mito sin autor vincule chunks a `MitoLeyenda`.
"""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.database.insertor import insertar_ficha
from src.ingestion.schemas import ChunkSchema, FichaLiterariaSchema, MitoLeyendaSchema, RevistaSchema


class FakeSession:
    def __init__(self):
        self.calls = []

    def run(self, query, **params):
        self.calls.append((query, params))
        return None


def _chunk():
    return ChunkSchema(
        chunk_id="chunk_demo_0001",
        source_file="demo.pdf",
        order=1,
        texto="texto de ejemplo para embeddings",
        metadata={"origen": "test"},
    )


def test_revista_sin_autor():
    session = FakeSession()
    ficha = FichaLiterariaSchema(
        autor=None,
        revistas=[
            RevistaSchema(
                titulo="Horizontes",
                idioma_original="español",
            )
        ],
        chunks=[_chunk()],
    )
    insertar_ficha(ficha, session)

    queries = "\n".join(q for q, _ in session.calls)
    ok_revista = "MERGE (r:Revista {titulo: $titulo})" in queries
    ok_chunk = "MATCH (e:Revista {fichaId: $entidadId})" in queries and "MERGE (e)-[:TIENE_CHUNK]->(c)" in queries
    return ok_revista and ok_chunk


def test_mito_sin_autor():
    session = FakeSession()
    ficha = FichaLiterariaSchema(
        autor=None,
        mitos_leyendas=[
            MitoLeyendaSchema(
                titulo="El cocuyo y la zarzamora",
                comunidad_creadora="Pemon",
                idioma_original="español",
                tema_principal="naturaleza",
            )
        ],
        chunks=[_chunk()],
    )
    insertar_ficha(ficha, session)

    queries = "\n".join(q for q, _ in session.calls)
    ok_mito = "MERGE (ml:MitoLeyenda {titulo: $titulo})" in queries
    ok_chunk = "MATCH (e:MitoLeyenda {fichaId: $entidadId})" in queries and "MERGE (e)-[:TIENE_CHUNK]->(c)" in queries
    return ok_mito and ok_chunk


if __name__ == "__main__":
    print("=== Test insertor sin autor ===\n")
    r1 = test_revista_sin_autor()
    print(f"[{'OK' if r1 else 'FAIL'}] chunks de revista sin autor se vinculan a Revista")
    r2 = test_mito_sin_autor()
    print(f"[{'OK' if r2 else 'FAIL'}] chunks de mito sin autor se vinculan a MitoLeyenda")
    ok = int(r1) + int(r2)
    print(f"\n=== Resultado: {ok}/2 correcto ===")
    sys.exit(0 if ok == 2 else 1)
