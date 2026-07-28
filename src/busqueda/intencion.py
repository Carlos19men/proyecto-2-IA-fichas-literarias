"""Detección de rol/intención de la consulta (patrones con límites de palabra)."""

from __future__ import annotations

import re

from src.busqueda.normalizacion import normalizar_texto

# Roles canónicos del plan
ROL_IDENTIDAD = "identidad_autor"
ROL_ATRIBUCION = "atribucion_obra"
ROL_OBRAS_AUTOR = "obras_de_autor"
ROL_TEMATICO = "tematico"
ROL_MITO = "mito"
ROL_CONTENIDO = "contenido_documental"
ROL_GENERAL = "general"

# Compatibilidad con pesos RRF existentes
_ROL_A_INTENT_RRF = {
    ROL_IDENTIDAD: "identidad",
    ROL_ATRIBUCION: "obra",
    ROL_OBRAS_AUTOR: "obra",
    ROL_TEMATICO: "general",  # descubrimiento amplio (varias obras/autores)
    ROL_MITO: "mito",
    ROL_CONTENIDO: "contenido",
    ROL_GENERAL: "general",
}

# Roles donde conviene acotar a UNA entidad primaria
ROLES_ESTRICTOS = frozenset(
    {
        ROL_IDENTIDAD,
        ROL_ATRIBUCION,
        ROL_OBRAS_AUTOR,
        ROL_MITO,
        ROL_CONTENIDO,
    }
)


def _tiene(patron: str, q: str) -> bool:
    return re.search(patron, q, flags=re.IGNORECASE) is not None


def es_consulta_tematica(query: str) -> bool:
    """
    Preguntas de descubrimiento: listas / obras sobre un tema.
    No confundir con 'qué obras escribió X'.
    """
    q = normalizar_texto(query)
    if not q:
        return False

    # Ya apunta a un autor concreto → no es temático
    if _tiene(r"\b(escribio|compilo|publico)\b", q) and _tiene(
        r"\b(que\s+obras?|obras?)\b", q
    ):
        return False

    # obras que tratan / hablan / abordan…
    if _tiene(
        r"\b(obras?|novelas?|cuentos?|poemarios?|libros?)\s+"
        r"(que\s+)?(tratan|hablan|abordan|mencionan|tocan)\b",
        q,
    ):
        return True

    # obras sobre / acerca de …
    if _tiene(
        r"\b(obras?|novelas?|cuentos?|poemarios?|libros?)\s+(sobre|acerca de)\b",
        q,
    ):
        return True

    # obras de <tema> (no confundir con "obras de Teresa")
    if _tiene(
        r"\b(obras?|novelas?|cuentos?|poemarios?|libros?)\s+de\s+"
        r"(el\s+|la\s+|los\s+|las\s+)?"
        r"(amor|desamor|muerte|guerra|exilio|soledad|paisaje|mito|leyenda|"
        r"historia|naturaleza|orinoco|guayana|bolivar|tema)\b",
        q,
    ):
        return True

    # lista / enumera / dame … obras
    if _tiene(
        r"\b(lista|enumera|menciona|recomienda|dame)\b.*\b"
        r"(obras?|novelas?|cuentos?|poemarios?|libros?)\b",
        q,
    ):
        return True

    # qué/cuáles obras … (tema / sobre / tratan / hay) sin verbo de autoría
    if _tiene(r"\b(que|cuales)\s+(obras?|novelas?|cuentos?|poemarios?|libros?)\b", q):
        if _tiene(r"\b(tratan|sobre|tema|tematica|hablan|hay|abordan)\b", q):
            return True
        # "qué obras" sin "escribió/de <autor>": descubrimiento
        if not _tiene(r"\b(de|del|de la)\s+[a-z]{3,}\b", q):
            return True

    # autores / libros que escriben|hablan sobre …
    if _tiene(
        r"\b(autores?|escritores?|poetas?|libros?)\s+"
        r"(que\s+)?(escriben|hablan|tratan|abordan)\s+(sobre|de)\b",
        q,
    ):
        return True

    # tema / temática literaria genérica
    if _tiene(r"\b(tematica|temas?\s+literari)\b", q):
        return True

    return False


def detectar_rol(query: str) -> str:
    """
    Detecta el rol de la pregunta con patrones más precisos que substrings.
    Evita que 'quién escribió' caiga en identidad por contener 'quién es'.
    Evita que 'qué obras tratan de X' caiga en obras_de_autor.
    """
    q = normalizar_texto(query)
    if not q:
        return ROL_GENERAL

    # Catálogos globales (listas completas de la base de datos)
    # Se usa $ o se restringe el final para que no atrape: "lístame los autores que escribieron sobre la muerte"
    if _tiene(r"^(lista|listame|dime|cuales\s+son|muestrame|mencioname).*(autores|escritores|poetas)\s*(que\s+conoces|de\s+la\s+base\s+de\s+datos|que\s+tienes|registrados)?\s*$", q):
        return "lista_autores"
    if _tiene(r"^(lista|listame|dime|cuales\s+son|muestrame|mencioname).*(obras|libros|poemarios|novelas|cuentos)\s*(que\s+conoces|de\s+la\s+base\s+de\s+datos|que\s+tienes|registradas)?\s*$", q):
        return "lista_obras"
    if _tiene(r"^(lista|listame|dime|cuales\s+son|muestrame|mencioname).*(mitos|leyendas)\s*(que\s+conoces|de\s+la\s+base\s+de\s+datos|que\s+tienes|registrados)?\s*$", q):
        return "lista_mitos"
    if _tiene(r"^(lista|listame|dime|cuales\s+son|muestrame|mencioname).*(revistas|periodicos|magazines)\s*(que\s+conoces|de\s+la\s+base\s+de\s+datos|que\s+tienes|registradas)?\s*$", q):
        return "lista_revistas"
    if _tiene(r"^(lista|listame|dime|cuales\s+son|muestrame|mencioname).*(agrupaciones|grupos|movimientos)\s*(que\s+conoces|de\s+la\s+base\s+de\s+datos|que\s+tienes|registradas)?\s*$", q):
        return "lista_agrupaciones"
    if _tiene(r"^(lista|listame|dime|cuales\s+son|muestrame|mencioname).*(antologias|compilaciones)\s*(que\s+conoces|de\s+la\s+base\s+de\s+datos|que\s+tienes|registradas)?\s*$", q):
        return "lista_antologias"

    # Contenido documental / libro
    if _tiene(
        r"\b(protagonista|pagina|capitulo|extracto|cita|fragmento|texto del|en el libro|segun el (libro|pdf)|pdf)\b",
        q,
    ):
        return ROL_CONTENIDO

    # Atribución: quién escribió / autor de / compiló (q ya sin tildes)
    if _tiene(
        r"\bquien\s+(escribio|compilo|redacto)\b",
        q,
    ) or _tiene(r"\b(autor|autora|compilador|compiladora)\s+de\b", q):
        return ROL_ATRIBUCION

    # Descubrimiento temático ANTES de obras_de_autor
    # ("qué obras tratan del desamor" no es catálogo de un autor)
    if es_consulta_tematica(q):
        return ROL_TEMATICO

    # Obras de un autor (catálogo personal)
    if _tiene(r"\bque\s+obras?(?:\s+\w+){0,3}\s+(escribio|compilo|publico|tiene)\b", q) or _tiene(
        r"\b(obras?|poemarios?|novelas?|cuentos?)(?:\s+\w+){0,3}\s+(escribio|compilo)\b",
        q,
    ) or _tiene(
        r"\b(obras?|poemarios?|novelas?|cuentos?)\s+(de|del|de la)\b",
        q,
    ):
        return ROL_OBRAS_AUTOR

    # Mito / leyenda
    if _tiene(r"\b(mito|leyenda|serpiente)\b", q):
        return ROL_MITO

    # Identidad de autor
    if _tiene(r"\b(quien\s+es|quien\s+fue)\b", q) or _tiene(r"\b(biografia|nacio|vida\s+de)\b", q):
        return ROL_IDENTIDAD

    # Contenido genérico “de qué trata” (obra concreta, no lista temática)
    if _tiene(r"\b(de que trata|trata de|resumen|sinopsis)\b", q):
        return ROL_CONTENIDO

    # Obra genérica (título / publicación) sin atribución ni tema
    if _tiene(r"\b(obra|novela|poemario|cuento|titulo|publico)\b", q):
        return ROL_ATRIBUCION

    return ROL_GENERAL


def detectar_intencion(query: str) -> str:
    """Compat: mapea rol → clave de pesos RRF (identidad/obra/contenido/general/mito)."""
    return _ROL_A_INTENT_RRF.get(detectar_rol(query), "general")
