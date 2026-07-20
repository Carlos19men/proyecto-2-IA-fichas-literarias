"""
Funciones de formateo de datos para el front-end.

Convierte los datos enriquecidos del grafo en texto legible para el LLM
y en objetos metadata compatibles con el componente LiteraryCard.
"""

from typing import Dict, List, Optional


def formatear_contexto(datos_enriquecidos: dict) -> str:
    """Convierte los datos enriquecidos en texto legible para el LLM."""
    partes: List[str] = []

    autor = datos_enriquecidos.get("autor")
    if autor:
        nombre = f"{autor.get('nombres', '')} {autor.get('apellidos', '')}".strip()
        partes.append(f"AUTOR: {nombre}")
        # nombre_completo puede ser diferente al compuesto
        nc = autor.get("nombre_completo", "")
        if nc and nc.strip() != nombre:
            partes.append(f"  Nombre completo: {nc}")
        _agregar_si_existe(partes, autor, "seudonimo", "Seudónimo")
        _agregar_si_existe(partes, autor, "sexo", "Sexo")
        _agregar_si_existe(partes, autor, "fecha_nacimiento", "Nacimiento")
        _agregar_si_existe(partes, autor, "fecha_fallecimiento", "Fallecimiento")

        # Lugar de nacimiento compuesto
        lugar_nac = _construir_lugar(autor, prefijo="lugar_nacimiento")
        if lugar_nac:
            partes.append(f"  Lugar de nacimiento: {lugar_nac}")

        # Lugar de fallecimiento compuesto
        lugar_fall = _construir_lugar(autor, prefijo="lugar_fallecimiento")
        if lugar_fall:
            partes.append(f"  Lugar de fallecimiento: {lugar_fall}")

        _agregar_si_existe(partes, autor, "actividad_relevante", "Actividad")
        _agregar_si_existe(partes, autor, "contexto_vivio", "Contexto")
        _agregar_si_existe(partes, autor, "tematica_principal", "Temática principal")
        _agregar_si_existe(partes, autor, "genero_principal", "Género principal")
        _agregar_si_existe(partes, autor, "text", "Resumen biográfico")

        # Familiares destacados
        familiares = autor.get("familiares_destacados")
        if familiares:
            if isinstance(familiares, list) and familiares:
                fam_str = "; ".join(
                    f"{f.get('nombres', '')} {f.get('apellidos', '')} ({f.get('rol', '')})".strip()
                    for f in familiares if isinstance(f, dict)
                )
                if fam_str:
                    partes.append(f"  Familiares destacados: {fam_str}")
            elif isinstance(familiares, str) and familiares:
                partes.append(f"  Familiares destacados: {familiares}")

    for o in datos_enriquecidos.get("obras", []):
        partes.append(f"\nOBRA: {o.get('titulo', 'Sin título')}")
        _agregar_si_existe(partes, o, "genero", "Género")
        _agregar_si_existe(partes, o, "subgenero", "Subgénero")
        _agregar_si_existe(partes, o, "fecha_publicacion", "Publicación")
        _agregar_si_existe(partes, o, "editorial", "Editorial")
        lugar_pub = _construir_lugar(o, prefijo="lugar_publicacion")
        if lugar_pub:
            partes.append(f"  Lugar de publicación: {lugar_pub}")
        _agregar_si_existe(partes, o, "idioma_original", "Idioma")
        _agregar_si_existe(partes, o, "descripcion", "Descripción")
        _agregar_si_existe(partes, o, "protagonista", "Protagonista")
        _agregar_si_existe(partes, o, "personajes", "Personajes")

    for c in datos_enriquecidos.get("criticas", []):
        partes.append(f"\nCRÍTICA: {c.get('titulo', 'Sin título')}")
        _agregar_si_existe(partes, c, "tipo", "Tipo")
        _agregar_si_existe(partes, c, "autor_critica", "Autor de la crítica")
        _agregar_si_existe(partes, c, "autor", "Crítico")
        _agregar_si_existe(partes, c, "fecha_publicacion", "Fecha")
        _agregar_si_existe(partes, c, "referencia_bibliografica", "Referencia")
        _agregar_si_existe(partes, c, "descripcion_resumen", "Resumen")

    for ag in datos_enriquecidos.get("agrupaciones", []):
        partes.append(f"\nAGRUPACIÓN: {ag.get('nombre', 'Sin nombre')}")
        _agregar_si_existe(partes, ag, "fecha_inicio", "Fecha de inicio")
        _agregar_si_existe(partes, ag, "fecha_culminacion", "Fecha de culminación")
        lugar_enc = _construir_lugar(ag, prefijo="lugar_encuentros")
        if lugar_enc:
            partes.append(f"  Lugar de encuentros: {lugar_enc}")
        _agregar_si_existe(partes, ag, "caracteristica_general", "Característica")
        _agregar_si_existe(partes, ag, "actividades", "Actividades")
        # Integrantes
        integrantes = ag.get("integrantes")
        if integrantes:
            if isinstance(integrantes, list) and integrantes:
                int_str = "; ".join(
                    f"{i.get('nombres', '')} {i.get('apellidos', '')}".strip()
                    for i in integrantes if isinstance(i, dict)
                )
                if int_str:
                    partes.append(f"  Integrantes: {int_str}")
            elif isinstance(integrantes, str) and integrantes:
                partes.append(f"  Integrantes: {integrantes}")
        # Publicaciones de la agrupación
        publicaciones = ag.get("publicaciones")
        if publicaciones:
            if isinstance(publicaciones, list) and publicaciones:
                pub_str = "; ".join(
                    f"{p.get('titulo', '')} ({p.get('anio', '')})".strip()
                    for p in publicaciones if isinstance(p, dict)
                )
                if pub_str:
                    partes.append(f"  Publicaciones: {pub_str}")
            elif isinstance(publicaciones, str) and publicaciones:
                partes.append(f"  Publicaciones: {publicaciones}")

    for m in datos_enriquecidos.get("mitos", []):
        partes.append(f"\nMITO/LEYENDA: {m.get('titulo', 'Sin título')}")
        _agregar_si_existe(partes, m, "comunidad_creadora", "Comunidad creadora")
        _agregar_si_existe(partes, m, "idioma_original", "Idioma original")
        lugar_dif = _construir_lugar(m, prefijo="lugar_difusion")
        if lugar_dif:
            partes.append(f"  Lugar de difusión: {lugar_dif}")
        _agregar_si_existe(partes, m, "tema_principal", "Tema")
        _agregar_si_existe(partes, m, "descripcion", "Descripción")
        _agregar_si_existe(partes, m, "obra_referencia", "Fuente bibliográfica")
        texto_completo = m.get("texto_completo")
        if texto_completo:
            partes.append(f"  Texto: {str(texto_completo)[:800]}")

    documento = datos_enriquecidos.get("documento")
    if documento:
        partes.append(f"\nDOCUMENTO PDF: {documento.get('nombre', documento.get('doc_id', 'Sin nombre'))}")
        _agregar_si_existe(partes, documento, "total_paginas", "Páginas")
        _agregar_si_existe(partes, documento, "pages_ocr", "Páginas OCR")
        _agregar_si_existe(partes, documento, "texto_len", "Caracteres indexados")

    for ch in datos_enriquecidos.get("chunks", []):
        # Puede venir enriquecido ({chunk, documento, ...}) o plano
        if "chunk" in ch or "texto" in ch:
            texto = ch.get("texto") or (ch.get("chunk") or {}).get("texto") or ""
            nombre = (
                ch.get("source_file")
                or (ch.get("documento") or {}).get("nombre")
                or (ch.get("chunk") or {}).get("source_file")
                or "documento"
            )
            page = ch.get("page_start") or (ch.get("chunk") or {}).get("page_start")
            method = ch.get("method") or (ch.get("chunk") or {}).get("method")
            cita = f"pág. {page}" if page else "página desconocida"
            metodo = f", método={method}" if method else ""
            partes.append(f"\nFRAGMENTO ({nombre}, {cita}{metodo}):")
            if texto:
                partes.append(f"  {texto[:600]}")

    return "\n".join(partes) if partes else "No se encontró información relevante en la base de datos."


def construir_metadata_inteligente(datos: dict, primary_tipo: str = "general") -> Optional[dict]:
    """
    Construye la tarjeta metadata adecuada según la entidad principal encontrada.
    No asume siempre que el resultado es un Autor: si se encontró una Obra, muestra
    la tarjeta de la obra; si fue un Mito, la del mito; etc.
    """
    # Quitar clave interna antes de evaluar
    tipo = primary_tipo or datos.get("_primary_tipo", "general")

    if tipo == "Autor":
        return _metadata_autor(datos)

    if tipo == "Obra":
        return _metadata_obra(datos) or _metadata_autor(datos)

    if tipo == "MitoLeyenda":
        return _metadata_mito(datos)

    if tipo == "Critica":
        return _metadata_critica(datos)

    if tipo == "Agrupacion":
        return _metadata_agrupacion(datos)

    # Chunk o DocumentoPDF: mostrar tarjeta de lo que tenemos disponible
    if tipo in ("Chunk", "DocumentoPDF"):
        # Preferir obra si el chunk viene de un libro vinculado a una obra
        if datos.get("obra"):
            return _metadata_obra(datos)
        if datos.get("autor"):
            return _metadata_autor(datos)
        return _metadata_documento(datos)

    # general / otros: usar lo que haya
    if datos.get("obra"):
        return _metadata_obra(datos)
    if datos.get("autor"):
        return _metadata_autor(datos)
    if datos.get("mitos"):
        return _metadata_mito(datos)
    if datos.get("criticas"):
        return _metadata_critica(datos)
    if datos.get("agrupaciones"):
        return _metadata_agrupacion(datos)
    return None


# ─── Constructores internos por tipo ──────────────────────────────

def _metadata_autor(datos: dict) -> Optional[dict]:
    """Tarjeta centrada en un Autor."""
    autor = datos.get("autor")
    if not autor:
        return None
    nombre = f"{autor.get('nombres', '')} {autor.get('apellidos', '')}".strip()
    if not nombre:
        return None
    lugar = _construir_lugar(autor, prefijo="lugar_nacimiento") or "Venezuela"
    periodo_partes = []
    if autor.get("fecha_nacimiento"):
        periodo_partes.append(str(autor["fecha_nacimiento"]))
    if autor.get("fecha_fallecimiento"):
        periodo_partes.append(str(autor["fecha_fallecimiento"]))
    periodo = "–".join(periodo_partes)
    disciplina = autor.get("genero_principal", "Literatura")
    imagenes, audios, pdfs = _clasificar_multimedia(autor, datos.get("multimedia", []))
    return {
        "tipo": "autor",
        "nombre": nombre,
        "disciplina": disciplina,
        "periodo": periodo,
        "lugar": lugar,
        "imagenes": imagenes or None,
        "audios": audios or None,
        "pdfs": pdfs or None,
    }


def _metadata_obra(datos: dict) -> Optional[dict]:
    """Tarjeta centrada en una Obra literaria."""
    obra = datos.get("obra")
    if not obra:
        return None
    titulo = obra.get("titulo", "").strip()
    if not titulo:
        return None
    autor = datos.get("autor") or {}
    nombre_autor = f"{autor.get('nombres', '')} {autor.get('apellidos', '')}".strip()
    genero = obra.get("genero") or autor.get("genero_principal", "Literatura")
    periodo = str(obra["fecha_publicacion"]) if obra.get("fecha_publicacion") else ""
    editorial = obra.get("editorial", "")
    lugar = _construir_lugar(autor, prefijo="lugar_nacimiento") or "Venezuela"
    imagenes, audios, pdfs = _clasificar_multimedia(autor, datos.get("multimedia", []))
    return {
        "tipo": "obra",
        "nombre": titulo,
        "disciplina": genero,
        "periodo": periodo,
        "lugar": editorial or lugar,
        "autor": nombre_autor or None,
        "descripcion": obra.get("descripcion") or None,
        "imagenes": imagenes or None,
        "audios": audios or None,
        "pdfs": pdfs or None,
    }


def _metadata_mito(datos: dict) -> Optional[dict]:
    """Tarjeta centrada en un Mito o Leyenda."""
    mitos = datos.get("mitos") or []
    if not mitos:
        return None
    mito = mitos[0]
    titulo = mito.get("titulo", "").strip()
    if not titulo:
        return None
    return {
        "tipo": "mito",
        "nombre": titulo,
        "disciplina": "Mito / Leyenda",
        "periodo": "",
        "lugar": mito.get("region") or "Estado Bolívar",
        "descripcion": mito.get("descripcion") or mito.get("tema_principal") or None,
        "imagenes": None,
        "audios": None,
        "pdfs": None,
    }


def _metadata_critica(datos: dict) -> Optional[dict]:
    """Tarjeta centrada en una Crítica literaria."""
    criticas = datos.get("criticas") or []
    if not criticas:
        return None
    critica = criticas[0]
    titulo = critica.get("titulo", "").strip()
    if not titulo:
        return None
    autor_critica = critica.get("autor_critica", "")
    autor_ctx = datos.get("autor") or {}
    nombre_autor = f"{autor_ctx.get('nombres', '')} {autor_ctx.get('apellidos', '')}".strip()
    return {
        "tipo": "critica",
        "nombre": titulo,
        "disciplina": "Crítica Literaria",
        "periodo": str(critica.get("fecha_publicacion", "")),
        "lugar": autor_critica or nombre_autor or "Venezuela",
        "descripcion": critica.get("descripcion_resumen") or None,
        "imagenes": None,
        "audios": None,
        "pdfs": None,
    }


def _metadata_agrupacion(datos: dict) -> Optional[dict]:
    """Tarjeta centrada en una Agrupación literaria."""
    agrupaciones = datos.get("agrupaciones") or []
    if not agrupaciones:
        return None
    ag = agrupaciones[0]
    nombre = ag.get("nombre", "").strip()
    if not nombre:
        return None
    return {
        "tipo": "agrupacion",
        "nombre": nombre,
        "disciplina": "Agrupación Literaria",
        "periodo": str(ag.get("periodo", "")),
        "lugar": ag.get("ciudad") or "Estado Bolívar",
        "descripcion": ag.get("caracteristica_general") or None,
        "imagenes": None,
        "audios": None,
        "pdfs": None,
    }


def _metadata_documento(datos: dict) -> Optional[dict]:
    """Tarjeta para un DocumentoPDF sin entidad literaria asociada."""
    doc = datos.get("documento")
    if not doc:
        return None
    nombre = doc.get("nombre") or doc.get("doc_id", "").strip()
    if not nombre:
        return None
    return {
        "tipo": "documento",
        "nombre": nombre,
        "disciplina": "Documento PDF",
        "periodo": "",
        "lugar": "Estado Bolívar",
        "imagenes": None,
        "audios": None,
        "pdfs": None,
    }


# Mantener alias para compatibilidad con código externo que aún los importe
def construir_metadata_autor(datos: dict) -> Optional[dict]:
    """Alias de compatibilidad → usa _metadata_autor."""
    return _metadata_autor(datos)


def construir_metadata_obra(datos: dict) -> Optional[dict]:
    """Alias de compatibilidad → usa _metadata_obra."""
    return _metadata_obra(datos)




# ─── Funciones auxiliares privadas ────────────────────────────────

def _agregar_si_existe(partes: List[str], nodo: dict, campo: str, etiqueta: str) -> None:
    """Agrega una línea al contexto solo si el campo existe y no está vacío."""
    valor = nodo.get(campo)
    if valor:
        partes.append(f"  {etiqueta}: {valor}")


def _construir_lugar(nodo: dict, prefijo: str) -> str:
    """Construye una cadena de lugar a partir de campos ciudad/estado/país."""
    partes = []
    for sufijo in ["_ciudad", "_estado", "_pais"]:
        valor = nodo.get(f"{prefijo}{sufijo}")
        if valor:
            partes.append(valor)
    return ", ".join(partes)


def _clasificar_multimedia(autor: dict, multimedia_nodos: list) -> tuple:
    """
    Clasifica los archivos multimedia en imagenes, audios y pdfs.
    Toma datos tanto del propio nodo Autor como de nodos Multimedia relacionados.
    """
    imagenes: List[str] = []
    audios: List[str] = []
    pdfs: List[str] = []

    # Multimedia directa del nodo Autor
    if autor.get("imagen_autor"):
        imagenes.append(autor["imagen_autor"])
    if autor.get("audio_voz"):
        audios.append(autor["audio_voz"])

    # Multimedia de nodos relacionados
    for m in multimedia_nodos:
        tipo = (m.get("tipo") or "").lower()
        enlace = m.get("enlace", "")
        if not enlace:
            continue
        if tipo == "imagen":
            imagenes.append(enlace)
        elif tipo == "audio":
            audios.append(enlace)
        elif tipo == "pdf":
            pdfs.append(enlace)

    return imagenes, audios, pdfs
