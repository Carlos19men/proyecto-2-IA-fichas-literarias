"""
Módulo de inserción en Neo4j.

Toma un objeto FichaLiterariaSchema completamente poblado
(con embeddings ya generados) y lo persiste en el grafo
usando MERGE para evitar duplicados.

Relaciones creadas:
  (Autor)-[:ESCRIBIO]->(Obra)
  (Autor)-[:COMPILO]->(Antologia|Obra)  # compilador de antologías
  (Critica)-[:CRITICA_DE]->(Autor)
  (Critica)-[:CRITICA_DE]->(Obra) [si la crítica menciona la obra]
  (Multimedia)-[:ASOCIADA_A]->(Autor | Obra | Revista | Antologia | MitoLeyenda)
  (DocumentoPDF)-[:REFERENCIA_A]->(Autor | Obra | Revista | Antologia | MitoLeyenda)
  (Multimedia)-[:REPRESENTA]->(DocumentoPDF)
  (Autor)-[:PERTENECE_A]->(Agrupacion)
  (Persona)-[:PERTENECE_A]->(Agrupacion)
  (Agrupacion)-[:PUBLICO]->(PublicacionAgrupacion)
  (Autor)-[:PARTICIPO_EN]->(Revista)
  (Persona)-[:CREO]->(Revista)
  (Revista)-[:PUBLICA]->(Obra)
  (Antologia)-[:CONTIENE_OBRAS_DE]->(Autor)
  (Antologia)-[:CONTIENE]->(Obra)
  (Autor)-[:RELACIONADO_CON]->(MitoLeyenda)
  (Autor)-[:TIENE_FAMILIAR]->(Persona)
  (Autor)-[:TIENE_CHUNK]->(Chunk)
  (Obra|Revista|MitoLeyenda|Antologia)-[:TIENE_CHUNK]->(Chunk)  # libros por destino

Escritor canónico PRO-32 (ver docs/CONTRATO_INGESTA.md).
MERGE siempre por fichaId / chunk_id / doc_id — nunca por nombre/titulo global.
"""

import hashlib
import json
from typing import Optional, List, Any
from neo4j import Session

from src.config import Config
from src.ingestion.schemas import (
    FichaLiterariaSchema,
    AutorSchema,
    ObraSchema,
    CriticaSchema,
    AgrupacionSchema,
    RevistaSchema,
    AntologiaSchema,
    MitoLeyendaSchema,
    Multimedia,
    ChunkSchema,
    Lugar,
    Persona,
)


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def generar_id(prefijo: str, texto: str) -> str:
    """Genera un identificador único determinista a partir de un texto."""
    texto_limpio = "".join(c for c in texto if c.isalnum() or c == "_").lower()
    hash_val = hashlib.md5(texto.encode("utf-8")).hexdigest()[:8]
    return f"{prefijo}_{texto_limpio[:20]}_{hash_val}".upper()


def _lugar_a_props(lugar: Optional[Lugar], prefijo: str) -> dict:
    """
    Convierte un objeto Lugar en propiedades planas para Cypher.
    Ej: lugar_nacimiento → lugar_nacimiento_ciudad, ..._estado, etc.
    """
    if lugar is None:
        return {}
    return {
        f"{prefijo}_ciudad":    lugar.ciudad,
        f"{prefijo}_municipio": lugar.municipio,
        f"{prefijo}_estado":    lugar.estado,
        f"{prefijo}_pais":      lugar.pais,
    }


def _limpiar(props: dict) -> dict:
    """Elimina claves con valor None para no sobrescribir datos existentes."""
    return {k: v for k, v in props.items() if v is not None}


def _embedding_props(obj: Any) -> dict:
    """Extrae embedding + metadatos de versión si existen."""
    emb = getattr(obj, "embedding", None)
    return _limpiar({
        "embedding": emb,
        "embedding_model": getattr(obj, "embedding_model", None) or (
            Config.OLLAMA_EMBEDDING_MODEL if emb is not None else None
        ),
        "embedding_dimension": getattr(obj, "embedding_dimension", None) or (
            Config.EMBEDDING_DIMENSION if emb is not None else None
        ),
        "embedding_version": getattr(obj, "embedding_version", None) or (
            Config.EMBEDDING_VERSION if emb is not None else None
        ),
    })


def multimedia_ficha_id(media: Multimedia) -> str:
    """Identidad canónica: MEDIA_<doc_id|media_id> o hash del enlace."""
    doc_id = getattr(media, "doc_id", None)
    if doc_id:
        return f"MEDIA_{doc_id}"
    media_id = getattr(media, "media_id", None)
    if media_id:
        return f"MEDIA_{media_id}"
    return generar_id("MULTIMEDIA", media.enlace or "sin_enlace")


# ---------------------------------------------------------------------------
# Inserción de nodos individuales
# ---------------------------------------------------------------------------

def _upsert_autor(session: Session, autor: AutorSchema) -> str:
    """Inserta o actualiza el nodo Autor. Retorna su fichaId."""
    autor_id = generar_id("AUTOR", f"{autor.nombres}_{autor.apellidos}")

    # Generar texto biográfico para el vector de búsqueda semántica si no está definido
    if not autor.text:
        bio_texto = f"{autor.nombres} {autor.apellidos}. "
        if autor.seudonimo:
            bio_texto += f"Conocido como {autor.seudonimo}. "
        if autor.actividad_relevante:
            bio_texto += f"{autor.actividad_relevante} "
        if autor.contexto_vivio:
            bio_texto += f"Vivió en el contexto: {autor.contexto_vivio} "
        if autor.tematica_principal:
            bio_texto += f"Temas principales: {autor.tematica_principal} "
        autor.text = bio_texto.strip()

    props = _limpiar({
        "nombres":            autor.nombres,
        "apellidos":          autor.apellidos,
        "nombre_completo":    autor.nombre_completo or f"{autor.nombres} {autor.apellidos}",
        "sexo":               autor.sexo,
        "seudonimo":          autor.seudonimo,
        "fecha_nacimiento":   autor.fecha_nacimiento,
        "fecha_fallecimiento": autor.fecha_fallecimiento,
        "actividad_relevante": autor.actividad_relevante,
        "contexto_vivio":     autor.contexto_vivio,
        "tematica_principal": autor.tematica_principal,
        "genero_principal":   autor.genero_principal,
        "imagen_autor":       autor.imagen_autor,
        "audio_voz":          autor.audio_voz,
        "text":               autor.text,
        **_embedding_props(autor),
        **_lugar_a_props(autor.lugar_nacimiento, "lugar_nacimiento"),
        **_lugar_a_props(autor.lugar_fallecimiento, "lugar_fallecimiento"),
    })

    session.run(
        """
        MERGE (a:Autor {fichaId: $fichaId})
        ON CREATE SET a += $props, a.timestamp = datetime()
        ON MATCH  SET a += $props, a.timestamp = datetime()
        """,
        props=props,
        fichaId=autor_id,
    )
    return autor_id


def _upsert_familiar(session: Session, autor_id: str, fam: Persona) -> None:
    """Crea nodos de Persona para familiares y los relaciona con el Autor."""
    if not fam.nombres:
        return

    nombre_completo = f"{fam.nombres} {fam.apellidos or ''}".strip()
    session.run(
        """
        MATCH (a:Autor {fichaId: $autorId})
        MERGE (p:Persona {nombre_completo: $nombre_completo})
        ON CREATE SET
            p.nombres = $nombres,
            p.apellidos = $apellidos
        MERGE (a)-[r:TIENE_FAMILIAR]->(p)
        SET r.rol = $rol
        """,
        autorId=autor_id,
        nombre_completo=nombre_completo,
        nombres=fam.nombres,
        apellidos=fam.apellidos,
        rol=fam.rol or "Familiar"
    )


# Libros enteros van en Chunks; texto_completo en Obra/Revista solo admite textos cortos.
_MAX_TEXTO_COMPLETO_ENTIDAD = 25_000


def _texto_completo_corto(valor: Optional[str]) -> Optional[str]:
    """Evita persistir novelas en la propiedad; esos van como chunks."""
    if not valor:
        return None
    if len(valor) > _MAX_TEXTO_COMPLETO_ENTIDAD:
        return None
    return valor


def _upsert_obra(session: Session, obra: ObraSchema, autor_id: str) -> str:
    """Inserta o actualiza una Obra y la relaciona con su Autor."""
    obra_id = generar_id("OBRA", obra.titulo)

    props = _limpiar({
        "titulo":           obra.titulo,
        "genero":           obra.genero,
        "subgenero":        obra.subgenero,
        "fecha_publicacion": obra.fecha_publicacion,
        "editorial":        obra.editorial,
        "descripcion":      obra.descripcion,
        "texto_completo":   _texto_completo_corto(obra.texto_completo),
        "idioma_original":  obra.idioma_original,
        **_embedding_props(obra),
        **_lugar_a_props(obra.lugar_publicacion, "lugar_publicacion"),
    })

    session.run(
        """
        MATCH (a:Autor {fichaId: $autorId})
        MERGE (o:Obra {fichaId: $fichaId})
        ON CREATE SET o += $props
        ON MATCH  SET o += $props
        WITH a, o
        MERGE (a)-[:ESCRIBIO]->(o)
        """,
        autorId=autor_id,
        props=props,
        fichaId=obra_id,
    )
    return obra_id


def _upsert_critica(session: Session, critica: CriticaSchema, autor_id: str, obras_ids: List[str]) -> str:
    """Inserta una Crítica y la vincula al Autor y opcionalmente a Obras."""
    critica_id = generar_id("CRITICA", critica.titulo)

    props = _limpiar({
        "titulo":                  critica.titulo,
        "tipo":                    critica.tipo,
        "autor_critica":           critica.autor,
        "fecha_publicacion":       critica.fecha_publicacion,
        "referencia_bibliografica": critica.referencia_bibliografica,
        "descripcion_resumen":     critica.descripcion_resumen,
        **_embedding_props(critica),
    })

    session.run(
        """
        MATCH (a:Autor {fichaId: $autorId})
        MERGE (c:Critica {fichaId: $fichaId})
        ON CREATE SET c += $props
        ON MATCH  SET c += $props
        WITH a, c
        MERGE (c)-[:CRITICA_DE]->(a)
        """,
        autorId=autor_id,
        props=props,
        fichaId=critica_id,
    )

    # Conexión dinámica con obras
    for obra_id in obras_ids:
        session.run(
            """
            MATCH (c:Critica {fichaId: $criticaId})
            MATCH (o:Obra {fichaId: $obraId})
            WHERE toLower(c.titulo) CONTAINS toLower(o.titulo) 
               OR toLower(c.descripcion_resumen) CONTAINS toLower(o.titulo)
               OR toLower(c.referencia_bibliografica) CONTAINS toLower(o.titulo)
            MERGE (c)-[:CRITICA_DE]->(o)
            """,
            criticaId=critica_id,
            obraId=obra_id,
        )

    return critica_id


def _upsert_multimedia(
    session: Session,
    media: Multimedia,
    label_padre: str,
    match_padre: dict,
    *,
    entity_ficha_id: Optional[str] = None,
) -> None:
    """Inserta un nodo Multimedia y lo relaciona con el nodo padre.

    Si el multimedia trae ``doc_id`` (PDF V2), además crea
    ``(DocumentoPDF)-[:REFERENCIA_A]->(entidad)`` y persiste el vínculo en Mongo.
    """
    if not media.enlace and not getattr(media, "doc_id", None) and not getattr(media, "media_id", None):
        return
    media_id = multimedia_ficha_id(media)
    enlace = media.enlace
    if not enlace and getattr(media, "doc_id", None):
        enlace = f"/api/documentos/{media.doc_id}/archivo"
    if not enlace and getattr(media, "media_id", None):
        from src.ingestion.media.utils import media_enlace as _media_enlace

        enlace = _media_enlace(media.media_id)

    props = _limpiar({
        "enlace":     enlace,
        "tipo":       media.tipo,
        "restriccion": media.restriccion,
        "nombre":     getattr(media, "nombre", None),
        "doc_id":     getattr(media, "doc_id", None),
        "media_id":   getattr(media, "media_id", None),
        "mime_type":  getattr(media, "mime_type", None),
        "width":      getattr(media, "width", None),
        "height":     getattr(media, "height", None),
        **_embedding_props(media),
    })

    condicion = " AND ".join(f"n.{k} = ${k}" for k in match_padre)

    session.run(
        f"""
        MERGE (m:Multimedia {{fichaId: $mediaFichaId}})
        ON CREATE SET m += $props
        ON MATCH  SET m += $props
        WITH m
        MATCH (n:{label_padre}) WHERE {condicion}
        MERGE (m)-[:ASOCIADA_A]->(n)
        """,
        props=props,
        mediaFichaId=media_id,
        **match_padre,
    )

    doc_id = getattr(media, "doc_id", None)
    if not doc_id:
        return

    ficha_id = entity_ficha_id or match_padre.get("fichaId")
    if not ficha_id:
        rec = session.run(
            f"MATCH (n:{label_padre}) WHERE {condicion} RETURN n.fichaId AS fid LIMIT 1",
            **match_padre,
        ).single()
        ficha_id = rec["fid"] if rec else None
    if not ficha_id:
        return

    from src.ingestion.pdf.neo4j_projection import (
        link_document_to_entity,
        persist_document_entity_link,
    )

    if link_document_to_entity(session, doc_id, label_padre, ficha_id):
        persist_document_entity_link(doc_id, label_padre, ficha_id)


def _upsert_agrupacion(session: Session, ag: AgrupacionSchema, autor_id: Optional[str] = None) -> str:
    """Inserta una Agrupación y, si hay autor, la relaciona."""
    agrupacion_id = generar_id("AGRUPACION", ag.nombre)

    props = _limpiar({
        "nombre":              ag.nombre,
        "fecha_inicio":        ag.fecha_inicio,
        "fecha_culminacion":   ag.fecha_culminacion,
        "caracteristica_general": ag.caracteristica_general,
        "actividades":         ag.actividades,
        **_embedding_props(ag),
        **_lugar_a_props(ag.lugar_encuentros, "lugar_encuentros"),
    })

    session.run(
        """
        MERGE (ag:Agrupacion {fichaId: $fichaId})
        ON CREATE SET ag += $props
        ON MATCH  SET ag += $props
        """,
        props=props,
        fichaId=agrupacion_id,
    )
    if autor_id:
        session.run(
            """
            MATCH (a:Autor {fichaId: $autorId})
            MATCH (ag:Agrupacion {fichaId: $fichaId})
            MERGE (a)-[:PERTENECE_A]->(ag)
            """,
            autorId=autor_id,
            fichaId=agrupacion_id,
        )

    # Integrantes
    for intg in ag.integrantes:
        if not intg.nombres:
            continue
        nombre_completo = f"{intg.nombres} {intg.apellidos or ''}".strip()
        session.run(
            """
            MATCH (ag:Agrupacion {fichaId: $agrupacionId})
            MERGE (p:Persona {nombre_completo: $nombre_completo})
            ON CREATE SET
                p.nombres = $nombres,
                p.apellidos = $apellidos
            WITH ag, p
            MERGE (p)-[r:PERTENECE_A]->(ag)
            SET r.rol = $rol
            """,
            agrupacionId=agrupacion_id,
            nombre_completo=nombre_completo,
            nombres=intg.nombres,
            apellidos=intg.apellidos,
            rol=intg.rol or "Integrante"
        )

    # Publicaciones
    for pub in ag.publicaciones:
        session.run(
            """
            MATCH (ag:Agrupacion {fichaId: $agrupacionId})
            MERGE (p:PublicacionAgrupacion {titulo: $titulo, anio: $anio})
            ON CREATE SET
                p.resumen = $resumen
            WITH ag, p
            MERGE (ag)-[:PUBLICO]->(p)
            """,
            agrupacionId=agrupacion_id,
            titulo=pub.titulo,
            anio=pub.anio,
            resumen=pub.resumen
        )

    return agrupacion_id


def _upsert_revista(session: Session, revista: RevistaSchema, autor_id: Optional[str], obras_ids: List[str]) -> str:
    """Inserta una Revista y, si existe autor_id, la relaciona con el Autor."""
    revista_id = generar_id("REVISTA", revista.titulo)

    props = _limpiar({
        "titulo":              revista.titulo,
        "fecha_primer_numero": revista.fecha_primer_numero,
        "fecha_ultimo_numero": revista.fecha_ultimo_numero,
        "numeros_publicados":  revista.numeros_publicados,
        "editorial":           revista.editorial,
        "secciones":           revista.secciones,
        "descripcion":         revista.descripcion,
        "texto_completo":      _texto_completo_corto(revista.texto_completo),
        "text":                revista.text,
        "idioma_original":     revista.idioma_original,
        **_embedding_props(revista),
        **_lugar_a_props(revista.lugar_publicacion, "lugar_publicacion"),
    })

    session.run(
        """
        MERGE (r:Revista {fichaId: $fichaId})
        ON CREATE SET r += $props
        ON MATCH  SET r += $props
        """,
        props=props,
        fichaId=revista_id,
    )
    if autor_id:
        session.run(
            """
            MATCH (a:Autor {fichaId: $autorId})
            MATCH (r:Revista {fichaId: $fichaId})
            MERGE (a)-[:PARTICIPO_EN]->(r)
            """,
            autorId=autor_id,
            fichaId=revista_id,
        )

    # Creadores
    for creador in revista.creadores:
        if not creador.nombres:
            continue
        nombre_completo = f"{creador.nombres} {creador.apellidos or ''}".strip()
        session.run(
            """
            MATCH (r:Revista {fichaId: $revistaId})
            MERGE (p:Persona {nombre_completo: $nombre_completo})
            ON CREATE SET
                p.nombres = $nombres,
                p.apellidos = $apellidos
            WITH r, p
            MERGE (p)-[rel:CREO]->(r)
            SET rel.rol = $rol
            """,
            revistaId=revista_id,
            nombre_completo=nombre_completo,
            nombres=creador.nombres,
            apellidos=creador.apellidos,
            rol=creador.rol or "Creador"
        )

    # Relación Revista -> Obra
    for obra_id in obras_ids:
        session.run(
            """
            MATCH (r:Revista {fichaId: $revistaId})
            MATCH (o:Obra {fichaId: $obraId})
            WHERE toLower(r.descripcion) CONTAINS toLower(o.titulo) 
               OR toLower(r.secciones) CONTAINS toLower(o.titulo)
            MERGE (r)-[:PUBLICA]->(o)
            """,
            revistaId=revista_id,
            obraId=obra_id,
        )

    return revista_id


def _upsert_antologia(
    session: Session,
    antologia: AntologiaSchema,
    autor_id: Optional[str],
    obras_ids: List[str],
) -> str:
    """Inserta una Antología y, si hay autor, la relaciona."""
    antologia_id = generar_id("ANTOLOGIA", antologia.titulo)

    props = _limpiar({
        "titulo":             antologia.titulo,
        "autor_antologia":    antologia.autor,
        "genero":             antologia.genero,
        "fecha_publicacion":  antologia.fecha_publicacion,
        "editorial":          antologia.editorial,
        "descripcion":        antologia.descripcion,
        "idioma_original":    antologia.idioma_original,
        **_embedding_props(antologia),
        **_lugar_a_props(antologia.lugar_publicacion, "lugar_publicacion"),
    })

    session.run(
        """
        MERGE (an:Antologia {fichaId: $fichaId})
        ON CREATE SET an += $props
        ON MATCH  SET an += $props
        """,
        props=props,
        fichaId=antologia_id,
    )
    if autor_id:
        session.run(
            """
            MATCH (a:Autor {fichaId: $autorId})
            MATCH (an:Antologia {fichaId: $fichaId})
            MERGE (a)-[:COMPILO]->(an)
            MERGE (an)-[:CONTIENE_OBRAS_DE]->(a)
            """,
            autorId=autor_id,
            fichaId=antologia_id,
        )

    # Relación Antología -> Obra
    for obra_id in obras_ids:
        session.run(
            """
            MATCH (an:Antologia {fichaId: $antologiaId})
            MATCH (o:Obra {fichaId: $obraId})
            WHERE toLower(an.descripcion) CONTAINS toLower(o.titulo)
            MERGE (an)-[:CONTIENE]->(o)
            """,
            antologiaId=antologia_id,
            obraId=obra_id,
        )

    return antologia_id


def _upsert_mito_leyenda(session: Session, mito: MitoLeyendaSchema, autor_id: Optional[str]) -> str:
    """Inserta un Mito/Leyenda y, si se provee autor_id, lo relaciona con el Autor.

    En fichas de mito/leyenda sin autor biográfico, autor_id es None y el
    MitoLeyenda se persists como nodo principal (sin colgar de un Autor falso).
    """
    mito_id = generar_id("MITO", mito.titulo)

    props = _limpiar({
        "titulo":             mito.titulo,
        "comunidad_creadora": mito.comunidad_creadora,
        "idioma_original":    mito.idioma_original,
        "texto_completo":     mito.texto_completo,
        "tema_principal":     mito.tema_principal,
        "descripcion":        mito.descripcion,
        "obra_referencia":    mito.obra_referencia,
        "critica_referencia": json.dumps(mito.critica_referencia, ensure_ascii=False) if mito.critica_referencia else None,
        **_embedding_props(mito),
        **_lugar_a_props(mito.lugar_difusion, "lugar_difusion"),
    })

    session.run(
        """
        MERGE (ml:MitoLeyenda {fichaId: $fichaId})
        ON CREATE SET ml += $props
        ON MATCH  SET ml += $props
        """,
        props=props,
        fichaId=mito_id,
    )
    if autor_id:
        session.run(
            """
            MATCH (a:Autor {fichaId: $autorId})
            MATCH (ml:MitoLeyenda {fichaId: $fichaId})
            MERGE (a)-[:RELACIONADO_CON]->(ml)
            """,
            autorId=autor_id,
            fichaId=mito_id,
        )
    return mito_id


def _chunk_props(chunk: ChunkSchema) -> dict:
    return _limpiar({
        "chunk_id": chunk.chunk_id,
        "source_file": chunk.source_file,
        "order": chunk.order,
        "texto": chunk.texto,
        "metadata": json.dumps(chunk.metadata, ensure_ascii=False) if chunk.metadata is not None else None,
        "embedding": chunk.embedding,
        "doc_id": getattr(chunk, "doc_id", None),
        "page_start": getattr(chunk, "page_start", None),
        "page_end": getattr(chunk, "page_end", None),
    })


def _upsert_chunk(session: Session, chunk: ChunkSchema, autor_id: str) -> str:
    """Inserta o actualiza un nodo Chunk y lo vincula al autor."""
    props = _chunk_props(chunk)
    session.run(
        """
        MATCH (a:Autor {fichaId: $autorId})
        MERGE (c:Chunk {chunk_id: $chunk_id})
        ON CREATE SET c += $props
        ON MATCH  SET c += $props
        WITH a, c
        MERGE (a)-[:TIENE_CHUNK]->(c)
        """,
        autorId=autor_id,
        chunk_id=chunk.chunk_id,
        props=props,
    )
    return chunk.chunk_id


def _upsert_chunk_sin_autor(
    session: Session,
    chunk: ChunkSchema,
    entidad_id: str,
    label: str = "MitoLeyenda",
) -> str:
    """Inserta un nodo Chunk y lo vincula a una entidad (Obra, Revista, MitoLeyenda, …)."""
    props = _chunk_props(chunk)
    session.run(
        f"""
        MATCH (e:{label} {{fichaId: $entidadId}})
        MERGE (c:Chunk {{chunk_id: $chunk_id}})
        ON CREATE SET c += $props
        ON MATCH  SET c += $props
        WITH e, c
        MERGE (e)-[:TIENE_CHUNK]->(c)
        """,
        entidadId=entidad_id,
        chunk_id=chunk.chunk_id,
        props=props,
    )
    return chunk.chunk_id


def _persistir_chunks_ficha(
    session: Session,
    ficha: FichaLiterariaSchema,
    autor_id: Optional[str],
    *,
    parent_sin_autor_id: Optional[str] = None,
    parent_sin_autor_label: Optional[str] = None,
) -> None:
    """
    Persiste chunks colgándolos del destino literario (Obra/Revista/Mito) cuando
    hay metadata o multimedia asociada; si no, fallback a Autor o entidad raíz.
    """
    from src.ingestion.chunk_destino import resolver_padre_chunk

    for chunk in ficha.chunks:
        padre = resolver_padre_chunk(ficha, chunk, generar_id_fn=generar_id)
        if padre is not None:
            label, entidad_id = padre
            _upsert_chunk_sin_autor(session, chunk, entidad_id, label)
            continue
        if autor_id:
            _upsert_chunk(session, chunk, autor_id)
        elif parent_sin_autor_id and parent_sin_autor_label:
            _upsert_chunk_sin_autor(
                session, chunk, parent_sin_autor_id, parent_sin_autor_label
            )


# ---------------------------------------------------------------------------
# Función principal pública
# ---------------------------------------------------------------------------

def insertar_ficha(ficha: FichaLiterariaSchema, session: Session) -> str:
    """
    Persiste una FichaLiterariaSchema completa en Neo4j.
    Retorna el fichaId del autor insertado/actualizado, o el id del primer
    mito/leyenda cuando la ficha no tiene autor (p. ej. mitos/leyendas).
    """
    autor = ficha.autor
    autor_id: Optional[str] = None

    if autor is not None:
        # 1. Autor
        print(f"   📌 Insertando autor: {autor.nombres} {autor.apellidos}")
        autor_id = _upsert_autor(session, autor)

        # 2. Familiares destacados
        for fam in autor.familiares_destacados:
            _upsert_familiar(session, autor_id, fam)

        # 3. Obras
        obras_ids = []
        for obra in autor.obras:
            obra_id = _upsert_obra(session, obra, autor_id)
            obras_ids.append(obra_id)
            for media in obra.multimedia:
                _upsert_multimedia(
                    session, media, "Obra", {"fichaId": obra_id}, entity_ficha_id=obra_id
                )

        # 4. Críticas
        for critica in autor.criticas:
            _upsert_critica(session, critica, autor_id, obras_ids)

        # 5. Multimedia del autor
        for media in autor.multimedia:
            _upsert_multimedia(
                session, media, "Autor", {"fichaId": autor_id}, entity_ficha_id=autor_id
            )

        # 6. Agrupaciones
        for ag in ficha.agrupaciones:
            _upsert_agrupacion(session, ag, autor_id)

        # 7. Revistas
        for revista in ficha.revistas:
            revista_id = _upsert_revista(session, revista, autor_id, obras_ids)
            for media in revista.multimedia:
                _upsert_multimedia(
                    session,
                    media,
                    "Revista",
                    {"fichaId": revista_id},
                    entity_ficha_id=revista_id,
                )

        # 8. Antologías
        for antologia in ficha.antologias:
            antologia_id = _upsert_antologia(session, antologia, autor_id, obras_ids)
            for media in antologia.multimedia:
                _upsert_multimedia(
                    session,
                    media,
                    "Antologia",
                    {"fichaId": antologia_id},
                    entity_ficha_id=antologia_id,
                )
    else:
        obras_ids = []
        print("   📌 Ficha sin autor: insertando entidad principal sin nodo Autor.")

    # 9. Entidades sin autor (revistas, agrupaciones, antologías)
    primer_revista_id: Optional[str] = None
    primer_agrupacion_id: Optional[str] = None
    primer_antologia_id: Optional[str] = None
    if autor is None:
        for revista in ficha.revistas:
            revista_id = _upsert_revista(session, revista, autor_id, obras_ids)
            if primer_revista_id is None:
                primer_revista_id = revista_id
            for media in revista.multimedia:
                _upsert_multimedia(
                    session,
                    media,
                    "Revista",
                    {"fichaId": revista_id},
                    entity_ficha_id=revista_id,
                )
        for ag in ficha.agrupaciones:
            ag_id = _upsert_agrupacion(session, ag, None)
            if primer_agrupacion_id is None:
                primer_agrupacion_id = ag_id
        for antologia in ficha.antologias:
            antologia_id = _upsert_antologia(session, antologia, None, obras_ids)
            if primer_antologia_id is None:
                primer_antologia_id = antologia_id
            for media in antologia.multimedia:
                _upsert_multimedia(
                    session,
                    media,
                    "Antologia",
                    {"fichaId": antologia_id},
                    entity_ficha_id=antologia_id,
                )

    # 10. Mitos y Leyendas (pueden existir con o sin autor)
    primer_mito_id: Optional[str] = None
    for mito in ficha.mitos_leyendas:
        mito_id = _upsert_mito_leyenda(session, mito, autor_id)
        if primer_mito_id is None:
            primer_mito_id = mito_id
        for media in mito.multimedia:
            _upsert_multimedia(
                session,
                media,
                "MitoLeyenda",
                {"fichaId": mito_id},
                entity_ficha_id=mito_id,
            )

    # 11. Chunks al final: las entidades destino ya existen (Obra/Revista/Mito/Autor).
    if ficha.chunks:
        parent_id = None
        parent_label = None
        if autor_id is None:
            parent_id = (
                primer_mito_id
                or primer_revista_id
                or primer_antologia_id
                or primer_agrupacion_id
            )
            parent_label = (
                "MitoLeyenda" if primer_mito_id else
                "Revista" if primer_revista_id else
                "Antologia" if primer_antologia_id else
                "Agrupacion" if primer_agrupacion_id else None
            )
        _persistir_chunks_ficha(
            session,
            ficha,
            autor_id,
            parent_sin_autor_id=parent_id,
            parent_sin_autor_label=parent_label,
        )

    if autor is not None:
        print(f"   ✅ Ficha guardada: {autor.nombres} {autor.apellidos} | Obras: {len(autor.obras)} | Críticas: {len(autor.criticas)} | Chunks: {len(ficha.chunks)}")
        return autor_id
    print(
        f"   ✅ Ficha guardada sin autor | Revistas: {len(ficha.revistas)} | "
        f"Mitos/Leyendas: {len(ficha.mitos_leyendas)} | Chunks: {len(ficha.chunks)}"
    )
    return primer_mito_id or primer_revista_id or primer_antologia_id or primer_agrupacion_id or ""


def insertar_ficha_tx(ficha: FichaLiterariaSchema, driver=None) -> str:
    """
    Persiste la ficha completa dentro de una transacción Neo4j (execute_write).
    Evita grafos parciales ante fallos a mitad de inserción.
    """
    from src.database.connection import db as default_db

    drv = driver or default_db.driver
    if drv is None:
        raise RuntimeError("Neo4j driver no disponible")

    def _work(tx):
        return insertar_ficha(ficha, tx)

    with drv.session() as session:
        return session.execute_write(_work)
