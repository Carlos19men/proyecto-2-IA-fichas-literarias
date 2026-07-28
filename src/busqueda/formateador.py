"""
Funciones de formateo de datos para el front-end.

Convierte los datos enriquecidos del grafo en texto legible para el LLM
y en objetos metadata compatibles con el componente LiteraryCard.
"""

from typing import Dict, List, Optional


def formatear_contexto(datos_enriquecidos: dict) -> str:
    """Convierte los datos enriquecidos en texto legible para el LLM."""
    partes: List[str] = []

    primaria_tipo = datos_enriquecidos.get("entidad_primaria_tipo")
    primaria_etiqueta = datos_enriquecidos.get("entidad_primaria_etiqueta")
    modo_lista = (
        datos_enriquecidos.get("modo_tematico")
        or datos_enriquecidos.get("modo_multi")
        or primaria_tipo in {"Tematico", "Multi"}
    )
    if primaria_tipo or primaria_etiqueta:
        partes.append(
            f"ENTIDAD PRIMARIA: {primaria_tipo or '?'} — {primaria_etiqueta or ''}".strip(" —")
        )
        if modo_lista:
            partes.append(
                "  (Modo TEMÁTICO/MULTI: enumera las obras, fragmentos y entidades "
                "listadas abajo que respondan al tema; no te limites a un solo autor.)"
            )
        else:
            partes.append(
                "  (Responde SOLO con esta entidad y sus evidencias; "
                "no uses autores u obras no listados aquí.)"
            )

    autor = datos_enriquecidos.get("autor")
    # En listas temáticas: primero obras/evidencias; el autor suelto sesga al LLM
    if autor and not modo_lista:
        nombre = f"{autor.get('nombres', '')} {autor.get('apellidos', '')}".strip()
        rol = datos_enriquecidos.get("relacion_autor")
        etiqueta_autor = "AUTOR"
        if rol == "COMPILO":
            etiqueta_autor = "COMPILADOR"
        elif primaria_tipo in {"Obra", "Antologia"} and rol:
            etiqueta_autor = f"AUTOR ({rol})"
        partes.append(f"{etiqueta_autor}: {nombre}")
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

        # Bio completa solo si la entidad primaria ES el autor
        if primaria_tipo in (None, "Autor"):
            _agregar_si_existe(partes, autor, "actividad_relevante", "Actividad")
            _agregar_si_existe(partes, autor, "contexto_vivio", "Contexto")
            _agregar_si_existe(partes, autor, "tematica_principal", "Temática principal")
            _agregar_si_existe(partes, autor, "genero_principal", "Género principal")
            _agregar_si_existe(partes, autor, "text", "Resumen biográfico")

    obra = datos_enriquecidos.get("obra")
    if obra:
        partes.append(f"\nOBRA: {obra.get('titulo', 'Sin título')}")
        if obra.get("autor_nombre"):
            partes.append(f"  Autor: {obra['autor_nombre']}")
        _agregar_si_existe(partes, obra, "genero", "Género")
        _agregar_si_existe(partes, obra, "fecha_publicacion", "Publicación")
        _agregar_si_existe(partes, obra, "editorial", "Editorial")
        _agregar_si_existe(partes, obra, "descripcion", "Descripción")

    for o in datos_enriquecidos.get("obras", []):
        if obra and o.get("fichaId") and o.get("fichaId") == obra.get("fichaId"):
            continue
        # Evitar bibliografías enormes de autores secundarios (no en listas temáticas)
        if (
            not modo_lista
            and primaria_tipo
            and primaria_tipo != "Autor"
            and len(partes) > 40
        ):
            break
        partes.append(f"\nOBRA: {o.get('titulo', 'Sin título')}")
        if o.get("autor_nombre"):
            partes.append(f"  Autor: {o['autor_nombre']}")
        _agregar_si_existe(partes, o, "genero", "Género")
        _agregar_si_existe(partes, o, "fecha_publicacion", "Publicación")
        _agregar_si_existe(partes, o, "editorial", "Editorial")
        _agregar_si_existe(partes, o, "descripcion", "Descripción")

    antologia = datos_enriquecidos.get("antologia")
    if antologia:
        partes.append(f"\nANTOLOGÍA: {antologia.get('titulo', 'Sin título')}")
        _agregar_si_existe(partes, antologia, "autor_antologia", "Compilador (campo)")
        _agregar_si_existe(partes, antologia, "autor", "Compilador (campo)")
        _agregar_si_existe(partes, antologia, "descripcion", "Descripción")
        _agregar_si_existe(partes, antologia, "fecha_publicacion", "Publicación")

    for an in datos_enriquecidos.get("antologias", []):
        if antologia and an.get("fichaId") == antologia.get("fichaId"):
            continue
        partes.append(f"\nANTOLOGÍA: {an.get('titulo', 'Sin título')}")
        _agregar_si_existe(partes, an, "autor_antologia", "Compilador")
        _agregar_si_existe(partes, an, "descripcion", "Descripción")

    for c in datos_enriquecidos.get("criticas", []):
        partes.append(f"\nCRÍTICA: {c.get('titulo', 'Sin título')}")
        _agregar_si_existe(partes, c, "autor_critica", "Autor de la crítica")
        _agregar_si_existe(partes, c, "descripcion_resumen", "Resumen")

    for ag in datos_enriquecidos.get("agrupaciones", []):
        partes.append(f"\nAGRUPACIÓN: {ag.get('nombre', 'Sin nombre')}")
        _agregar_si_existe(partes, ag, "caracteristica_general", "Característica")

    mito = datos_enriquecidos.get("mito")
    if mito:
        partes.append(f"\nMITO/LEYENDA: {mito.get('titulo', 'Sin título')}")
        _agregar_si_existe(partes, mito, "descripcion", "Descripción")
        _agregar_si_existe(partes, mito, "tema_principal", "Tema")
        texto = mito.get("texto_completo") or ""
        if texto:
            partes.append(f"  Texto: {texto[:1200]}")

    for m in datos_enriquecidos.get("mitos", []):
        if mito and m.get("fichaId") == mito.get("fichaId"):
            continue
        partes.append(f"\nMITO/LEYENDA: {m.get('titulo', 'Sin título')}")
        _agregar_si_existe(partes, m, "descripcion", "Descripción")
        _agregar_si_existe(partes, m, "tema_principal", "Tema")
        texto = m.get("texto_completo") or ""
        if texto:
            partes.append(f"  Texto: {texto[:1200]}")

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


def construir_metadata_autor(datos: dict) -> Optional[dict]:
    """
    Construye el objeto metadata compatible con LiteraryCard.
    Solo si hay un autor probado ligado a la entidad primaria.
    No inventa tarjeta para mitos sin autor.
    """
    primaria = datos.get("entidad_primaria_tipo")
    if primaria == "MitoLeyenda":
        return None

    autor = datos.get("autor")
    if not autor:
        return None

    # Para obra/antología: solo si la relación está marcada/probada
    if primaria in {"Obra", "Antologia"}:
        if not datos.get("relacion_autor") and not datos.get("autor_probado"):
            # Si el enriquecimiento trajo autor vía ESCRIBIO/COMPILO, aceptamos
            # (enriquecer_obra setea relacion_autor)
            pass

    nombre = f"{autor.get('nombres', '')} {autor.get('apellidos', '')}".strip()
    if not nombre:
        nombre = (autor.get("nombre_completo") or "").strip()
    if not nombre:
        return None

    lugar = _construir_lugar(autor, prefijo="lugar_nacimiento") or "Venezuela"

    # Periodo
    periodo_partes = []
    if autor.get("fecha_nacimiento"):
        periodo_partes.append(str(autor["fecha_nacimiento"]))
    if autor.get("fecha_fallecimiento"):
        periodo_partes.append(str(autor["fecha_fallecimiento"]))
    periodo = "–".join(periodo_partes)

    disciplina = autor.get("genero_principal", "Literatura")

    # Multimedia clasificada (solo del autor / datos ya acotados)
    imagenes, audios, pdfs = _clasificar_multimedia(autor, datos.get("multimedia", []))

    return {
        "nombre": nombre,
        "disciplina": disciplina,
        "periodo": periodo,
        "lugar": lugar,
        "imagenes": imagenes or None,
        "audios": audios or None,
        "pdfs": pdfs or None,
    }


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
