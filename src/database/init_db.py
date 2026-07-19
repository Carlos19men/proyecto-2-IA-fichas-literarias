from src.database.connection import db


def _crear_constraints(session):
    """
    Unicidad canónica por fichaId / doc_id / chunk_id.
    Los constraints legacy por nombre/titulo globales se eliminan si existen
    (colisionan con homónimos y títulos repetidos entre autores).
    """
    constraints = [
        ("unique_autor_ficha", "Autor", "fichaId"),
        ("unique_obra_ficha", "Obra", "fichaId"),
        ("unique_critica_ficha", "Critica", "fichaId"),
        ("unique_revista_ficha", "Revista", "fichaId"),
        ("unique_antologia_ficha", "Antologia", "fichaId"),
        ("unique_agrupacion_ficha", "Agrupacion", "fichaId"),
        ("unique_multimedia_ficha", "Multimedia", "fichaId"),
        ("unique_mitleyenda_ficha", "MitoLeyenda", "fichaId"),
        ("unique_documento_pdf_doc_id", "DocumentoPDF", "doc_id"),
        ("unique_chunk_chunk_id", "Chunk", "chunk_id"),
    ]

    legacy_drop = [
        "unique_autor_nombre",
        "unique_obra_titulo",
        "unique_revista_titulo",
        "unique_antologia_titulo",
        "unique_agrupacion_nombre",
        "unique_mitleyenda_titulo",
    ]
    for name in legacy_drop:
        try:
            session.run(f"DROP CONSTRAINT {name} IF EXISTS")
        except Exception as e:
            print(f"[WARN] No se pudo eliminar constraint legacy {name}: {e}")

    for name, label, prop in constraints:
        session.run(f"""
            CREATE CONSTRAINT {name} IF NOT EXISTS
            FOR (n:{label}) REQUIRE n.{prop} IS UNIQUE
        """)

    print("[OK] Restricciones de unicidad canónicas (fichaId / doc_id / chunk_id).")


def _crear_indices_fulltext(session):
    """Índices de texto completo para búsquedas por nombre y título."""
    try:
        # Recrear índice de crítica con autor_critica (propiedad real)
        session.run("DROP INDEX fulltext_critica_titles IF EXISTS")

        session.run("""
            CREATE FULLTEXT INDEX fulltext_autor_names IF NOT EXISTS
            FOR (a:Autor)
            ON EACH [a.nombres, a.apellidos, a.seudonimo, a.nombre_completo]
        """)

        session.run("""
            CREATE FULLTEXT INDEX fulltext_obra_titles IF NOT EXISTS
            FOR (o:Obra)
            ON EACH [o.titulo, o.descripcion]
        """)

        session.run("""
            CREATE FULLTEXT INDEX fulltext_critica_titles IF NOT EXISTS
            FOR (c:Critica)
            ON EACH [c.titulo, c.autor_critica, c.descripcion_resumen]
        """)

        session.run("""
            CREATE FULLTEXT INDEX fulltext_revista_names IF NOT EXISTS
            FOR (r:Revista)
            ON EACH [r.titulo, r.descripcion]
        """)

        session.run("""
            CREATE FULLTEXT INDEX fulltext_antologia_titles IF NOT EXISTS
            FOR (a:Antologia)
            ON EACH [a.titulo, a.descripcion]
        """)

        session.run("""
            CREATE FULLTEXT INDEX fulltext_agrupacion_names IF NOT EXISTS
            FOR (ag:Agrupacion)
            ON EACH [ag.nombre, ag.caracteristica_general]
        """)

        session.run("""
            CREATE FULLTEXT INDEX fulltext_mitleyenda_titles IF NOT EXISTS
            FOR (ml:MitoLeyenda)
            ON EACH [ml.titulo, ml.tema_principal, ml.descripcion]
        """)

        session.run("""
            CREATE FULLTEXT INDEX fulltext_documento_pdf IF NOT EXISTS
            FOR (d:DocumentoPDF)
            ON EACH [d.nombre, d.doc_id, d.content_sha256]
        """)

        session.run("""
            CREATE FULLTEXT INDEX fulltext_chunk_texto IF NOT EXISTS
            FOR (c:Chunk)
            ON EACH [c.texto, c.source_file, c.doc_id]
        """)
        print("[OK] Índices fulltext creados (crítica usa autor_critica).")
    except Exception as e:
        print(f"[WARN] No se pudieron crear algunos índices fulltext: {e}")


def _crear_indices_vectoriales(session):
    """Índices vectoriales 768d cosine (nomic-embed-text)."""
    dims = 768
    labels = [
        ("index_criticas_vector", "Critica"),
        ("index_autores_vector", "Autor"),
        ("index_multimedia_vector", "Multimedia"),
        ("index_obras_vector", "Obra"),
        ("index_chunks_vector", "Chunk"),
        ("index_mitos_vector", "MitoLeyenda"),
        ("index_revistas_vector", "Revista"),
        ("index_antologias_vector", "Antologia"),
        ("index_agrupaciones_vector", "Agrupacion"),
    ]
    try:
        for index_name, label in labels:
            session.run(f"""
                CREATE VECTOR INDEX {index_name} IF NOT EXISTS
                FOR (n:{label}) ON (n.embedding)
                OPTIONS {{
                  indexConfig: {{
                    `vector.dimensions`: {dims},
                    `vector.similarity_function`: "cosine"
                  }}
                }}
            """)
        print(f"[OK] Índices vectoriales creados ({len(labels)} tipos, {dims} dims, cosine).")
    except Exception as e:
        print(f"[WARN] No se pudieron crear índices vectoriales: {e}")


def configurar_base_de_datos():
    """
    Función principal de inicialización.
    Crea constraints, índices fulltext e índices vectoriales.

    Relaciones canónicas post-inserción: ver docs/CONTRATO_INGESTA.md
    """
    if not db.test_connection():
        return

    with db.driver.session() as session:
        print("[INFO] Configurando esquema del grafo literario (PRO-32)...")
        print("-" * 50)

        _crear_constraints(session)
        _crear_indices_fulltext(session)
        _crear_indices_vectoriales(session)

        print("-" * 50)
        print("[DONE] Base de datos preparada.")


if __name__ == "__main__":
    configurar_base_de_datos()
