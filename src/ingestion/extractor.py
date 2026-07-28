"""
extractor.py — Extrae datos estructurados de una ficha literaria (Word → Pydantic).

Mejoras respecto a la versión original:
  - Se inyecta `MAPPING_PROMPT_BLOCK` de field_mapping.py en el system-prompt.
  - El LLM recibe una tabla explícita Word-etiqueta → campo Python, eliminando
    ambigüedades en campos críticos (actividad_relevante, tematica_principal,
    audio_voz, imagen_autor, referencia_bibliografica, caracteristica_general).
  - Se añade un segundo nivel de instrucciones para campos compuestos
    (Lugar, Multimedia, listas de Persona).
  - Optimizado para evitar pérdidas de información con instrucciones estrictas de extracción literal.
  - Soporte robusto de fallback para extraer JSON si falla el modo estructurado nativo.
  - Saneamiento y normalización automática de datos JSON antes de la validación Pydantic para evitar excepciones comunes de tipos.
"""

import json
import re
from langchain_ollama import ChatOllama
from langchain_core.prompts import ChatPromptTemplate
from src.config import Config
from src.ingestion.schemas import FichaLiterariaSchema
from src.ingestion.field_mapping import get_prompt_mapping_block
from src.ingestion.mito_parser import (
    es_ficha_mitos,
    parsear_ficha_mitos_desde_texto,
    mapear_claves_planas_mito,
)
from src.ingestion.autor_parser import (
    es_ficha_autor,
    parsear_ficha_autor_desde_texto,
)
from src.ingestion.revista_parser import (
    es_ficha_revista,
    parsear_ficha_revista_desde_texto,
)
from src.ingestion.narrativo_parser import (
    es_ficha_narrativa,
    parsear_ficha_narrativa_desde_texto,
)
from src.ingestion.autor_utils import (
    extraer_actividad_relevante,
    extraer_perfil_literario,
    generar_resumen_autor,
    normalizar_texto_plano,
    unir_valores_multiples,
    completar_pais_en_lugar,
    completar_sexo_autor,
    resolver_sexo,
)
from src.ingestion.json_adapter import (
    adaptar_json_alternativo,
    extraer_revistas_del_texto,
    fusionar_revistas,
)


def normalizar_lugar(val) -> dict | None:
    """ Convierte valores de lugar en strings a un dict compatible con Lugar. """
    if not val:
        return None
    if isinstance(val, dict):
        return completar_pais_en_lugar(dict(val))
    if isinstance(val, str):
        val_clean = val.strip().lower()
        if val_clean in {"desconocido", "no disponible", "n/d", "s/d", "sin dato", "no especificado"}:
            return None
        # Remove trailing periods and spaces
        parts = [p.strip().rstrip(".") for p in val.split(",") if p.strip()]
        if not parts:
            return None
        
        result = {}
        for part in parts:
            part_lower = part.lower()
            if "pais" in part_lower or "venezuela" in part_lower:
                result["pais"] = part
            elif "estado" in part_lower or "provincia" in part_lower or part_lower == "bolivar":
                result["estado"] = part
            elif "municipio" in part_lower:
                result["municipio"] = part
            else:
                # Assign to first empty key in order: ciudad, municipio, estado, pais
                for key in ["ciudad", "municipio", "estado", "pais"]:
                    if key not in result:
                        result[key] = part
                        break
        return completar_pais_en_lugar(result)
    return None


def normalizar_persona(p) -> dict | None:
    """ Sanea y mapea un dict de persona para que cumpla con Persona (nombres, apellidos, rol). """
    if not isinstance(p, dict):
        return p
    p = dict(p)
    if "nombre" in p and "nombres" not in p:
        nombre = p.pop("nombre")
        partes = str(nombre).strip().split()
        p["nombres"] = partes[0] if partes else nombre
        if len(partes) > 1 and "apellidos" not in p:
            p["apellidos"] = " ".join(partes[1:])
    if "apellido" in p and "apellidos" not in p:
        p["apellidos"] = p.pop("apellido")
    return p


def extraer_string_de_multimedia(val) -> str | None:
    """ Convierte objetos multimedia u otros tipos devueltos por error en un string (ej. enlace/ruta). """
    if val is None or val is False:
        return None
    if isinstance(val, dict):
        enlace = val.get("enlace") or val.get("ruta") or val.get("url")
        if enlace:
            return str(enlace)
        return None
    texto = str(val).strip()
    return texto or None


def _sanear_texto_completo_entidad(entidad: dict) -> None:
    """
    El LLM a veces pone un objeto multimedia en texto_completo.
    Si trae enlace útil → multimedia; si no → None (los libros van por chunks).
    """
    if not isinstance(entidad, dict):
        return
    tc = entidad.get("texto_completo")
    if tc is None:
        return
    if isinstance(tc, str):
        return
    if isinstance(tc, dict):
        media = normalizar_multimedia(tc)
        if media:
            lista = entidad.get("multimedia")
            if not isinstance(lista, list):
                lista = []
            lista.append(media)
            entidad["multimedia"] = lista
        entidad["texto_completo"] = None
        return
    # listas u otros tipos
    entidad["texto_completo"] = None if not tc else str(tc)


def _sanear_obra_dict(o: dict) -> dict:
    """Normaliza un dict de obra para ObraSchema."""
    if "nombres" in o and "titulo" not in o:
        o["titulo"] = o.pop("nombres")
    if "nombre" in o and "titulo" not in o:
        o["titulo"] = o.pop("nombre")
    if "titulo" not in o or not o["titulo"]:
        o["titulo"] = "sin título"
    if "genero" not in o or not o["genero"]:
        o["genero"] = "desconocido"
    else:
        gen = o.get("genero")
        if isinstance(gen, list):
            o["genero"] = ", ".join(str(g) for g in gen)
    if "fecha_publicacion" not in o or o["fecha_publicacion"] is None:
        o["fecha_publicacion"] = "desconocida"
    else:
        o["fecha_publicacion"] = str(o["fecha_publicacion"])
    if "idioma_original" not in o or not o["idioma_original"]:
        o["idioma_original"] = "español"
    if "lugar_publicacion" in o:
        lugar = o["lugar_publicacion"]
        if isinstance(lugar, dict) and lugar.get("editorial") and not o.get("editorial"):
            o["editorial"] = lugar.pop("editorial", None)
        o["lugar_publicacion"] = normalizar_lugar(o.get("lugar_publicacion"))
    _sanear_texto_completo_entidad(o)
    if "multimedia" in o and isinstance(o["multimedia"], list):
        o["multimedia"] = [m for item in o["multimedia"] if item and (m := normalizar_multimedia(item))]
    elif "multimedia" in o and isinstance(o["multimedia"], dict):
        m = normalizar_multimedia(o["multimedia"])
        o["multimedia"] = [m] if m else []
    return o


def normalizar_multimedia(m) -> dict | None:
    """ Sanea un objeto de multimedia. """
    if not isinstance(m, dict):
        return m
    m = dict(m)
    if not m.get("enlace"):
        return None
    if "restriccion" in m and not m["restriccion"]:
        m["restriccion"] = None
    return m


def quitar_acentos_dict_keys(d):
    if isinstance(d, list):
        return [quitar_acentos_dict_keys(x) for x in d]
    if isinstance(d, dict):
        new_d = {}
        for k, v in d.items():
            k_clean = k.replace("í", "i").replace("ó", "o").replace("á", "a").replace("é", "e").replace("ú", "u")
            k_clean = k_clean.replace("Í", "I").replace("Ó", "O").replace("Á", "A").replace("É", "E").replace("Ú", "U")
            new_d[k_clean] = quitar_acentos_dict_keys(v)
        return new_d
    return d


def normalizar_json_antes_de_pydantic(data: dict) -> dict:
    """
    Sanea y normaliza la estructura del JSON devuelto por el LLM
    antes de instanciarlo con Pydantic, previniendo fallas de validación.
    """
    if not isinstance(data, dict):
        return data

    # Formato alternativo del LLM: {"system": ..., "data": [{type: ...}, ...]}
    adaptado = adaptar_json_alternativo(data)
    if adaptado:
        data = adaptado

    # Remover acentos de todas las claves (ej: críticas -> criticas, título -> titulo)
    data = quitar_acentos_dict_keys(data)

    # Mapear respuestas planas del LLM (Título, Comunidad creadora, etc.) → mitos_leyendas
    data = mapear_claves_planas_mito(data)

    # 1. Corregir claves de primer nivel con acentos o formas incorrectas
    mapeo_claves_raiz = {
        "criticas": "criticas",
        "antologias": "antologias",
        "agrupacion": "agrupaciones",
        "mitos_y_leyendas": "mitos_leyendas"
    }
    for k_inc, k_corr in mapeo_claves_raiz.items():
        if k_inc in data and k_corr not in data:
            data[k_corr] = data.pop(k_inc)

    # Revista singular → lista revistas
    if "revista" in data:
        rev = data.pop("revista")
        if isinstance(rev, dict):
            existentes = data.get("revistas") or []
            if not isinstance(existentes, list):
                existentes = [existentes]
            data["revistas"] = existentes + [rev]

    autor = data.get("autor")
    if not isinstance(autor, dict):
        # No forzamos un autor vacío en fichas que no tienen autor biográfico
        # (p. ej. mitos/leyendas). Antes se inyectaba un placeholder que luego
        # se rellenaba como "nombres=desconocido / apellidos=desconocido",
        # generando un nodo Autor falso en Neo4j.
        if data.get("mitos_leyendas"):
            data.pop("autor", None)
            autor = None
        else:
            autor = {}
            data["autor"] = autor

    if isinstance(autor, dict):
        # Mover posibles campos de autor que el LLM haya puesto erróneamente en la raíz
        for c_key in ["contexto_vivio", "lugar_vivio", "contexto", "marco_historico", "contexto_historico", 
                      "imagen_autor", "imagen_del_autor", "foto_autor", "audio_voz", "audio_del_autor",
                      "seudonimo", "pseudonimo", "genero_principal", "genero_principal_cultivado", "genero_cultivado"]:
            if c_key in data:
                val = data.pop(c_key)
                target_key = c_key
                if c_key in ["lugar_vivio", "contexto", "marco_historico", "contexto_historico"]:
                    target_key = "contexto_vivio"
                elif c_key == "pseudonimo":
                    target_key = "seudonimo"
                elif c_key in ["genero_principal_cultivado", "genero_cultivado"]:
                    target_key = "genero_principal"
                elif c_key in ["imagen_del_autor", "foto_autor"]:
                    target_key = "imagen_autor"
                elif c_key == "audio_del_autor":
                    target_key = "audio_voz"
                
                if target_key not in autor or autor[target_key] is None:
                    autor[target_key] = val

        # Corregir claves dentro de autor
        if "criticas" in autor and "criticas" not in autor:
            autor["criticas"] = autor.pop("criticas")
            
        for c_key in ["lugar_vivio", "contexto", "marco_historico", "contexto_historico"]:
            if c_key in autor and ("contexto_vivio" not in autor or autor["contexto_vivio"] is None):
                autor["contexto_vivio"] = autor.pop(c_key)

        if "pseudonimo" in autor and ("seudonimo" not in autor or autor["seudonimo"] is None):
            autor["seudonimo"] = autor.pop("pseudonimo")
            
        # Corregir genero_principal / genero_principal_cultivado / genero_cultivado
        if "genero_principal" not in autor or autor["genero_principal"] is None:
            for g_key in ["genero_principal_cultivado", "genero_cultivado", "genero"]:
                if g_key in autor:
                    autor["genero_principal"] = autor.pop(g_key)
                    break
            else:
                autor["genero_principal"] = "desconocido"

        # Asegurar que genero_principal sea string y no list
        gp = autor.get("genero_principal")
        if gp is not None:
            autor["genero_principal"] = unir_valores_multiples(gp) or "desconocido"

        # Seudónimos múltiples → cadena separada por comas
        if "seudonimo" in autor or "seudonimos" in autor:
            pseudo = autor.pop("seudonimos", None) or autor.get("seudonimo")
            autor["seudonimo"] = unir_valores_multiples(pseudo)
        if "pseudonimo" in autor and not autor.get("seudonimo"):
            autor["seudonimo"] = unir_valores_multiples(autor.pop("pseudonimo"))

        # Asegurar que tematica_principal sea string y no list
        tp = autor.get("tematica_principal")
        if isinstance(tp, list):
            autor["tematica_principal"] = ", ".join(str(t) for t in tp)
        elif tp is not None:
            autor["tematica_principal"] = str(tp)
        
        # Validaciones defensivas de campos obligatorios de Autor
        if "nombres" not in autor or not autor["nombres"]:
            autor["nombres"] = "desconocido"
        if "apellidos" not in autor or not autor["apellidos"]:
            autor["apellidos"] = "desconocido"
        completar_sexo_autor(autor)
        if not autor.get("genero_principal"):
            autor["genero_principal"] = "desconocido"

        # Corregir fechas en autor (deben ser string)
        for f_key in ["fecha_nacimiento", "fecha_fallecimiento"]:
            if f_key in autor and autor[f_key] is not None:
                autor[f_key] = str(autor[f_key])
        
        # Corregir lugares en Autor
        if "lugar_nacimiento" in autor:
            autor["lugar_nacimiento"] = normalizar_lugar(autor["lugar_nacimiento"])
        if "lugar_fallecimiento" in autor:
            autor["lugar_fallecimiento"] = normalizar_lugar(autor["lugar_fallecimiento"])
                
        # Corregir actividad_relevante (debe ser un string, no una lista)
        act = autor.get("actividad_relevante")
        if isinstance(act, list):
            lineas = []
            for item in act:
                if isinstance(item, dict):
                    tipo = item.get("tipo") or item.get("actividad") or item.get("cargo") or item.get("puesto") or item.get("funcion") or ""
                    lugar = item.get("lugar") or ""
                    periodo = item.get("periodo") or item.get("fecha") or item.get("fecha_inicio") or item.get("fecha_fin") or item.get("anio") or ""
                    partes = []
                    if tipo: partes.append(str(tipo))
                    if lugar: partes.append(f"en {lugar}")
                    if periodo: partes.append(f"({periodo})")
                    if partes:
                        lineas.append(" ".join(partes))
                else:
                    lineas.append(str(item))
            autor["actividad_relevante"] = "; ".join(lineas)
        elif act is None:
            autor["actividad_relevante"] = ""
        elif act:
            autor["actividad_relevante"] = normalizar_texto_plano(act)

        if autor.get("text"):
            autor["text"] = normalizar_texto_plano(autor["text"])

        # Corregir contexto_vivio (debe ser un string, no un dict)
        ctx = autor.get("contexto_vivio")
        if isinstance(ctx, dict):
            partes = []
            for k, v in ctx.items():
                if v:
                    partes.append(f"{k}: {v}")
            autor["contexto_vivio"] = ", ".join(partes)

        # Corregir familiares_destacados (descartar vacíos del LLM)
        fams = autor.get("familiares_destacados")
        if isinstance(fams, list):
            limpios = []
            for f in fams:
                if not f:
                    continue
                p = normalizar_persona(f)
                if not p:
                    continue
                if not any(p.get(k) for k in ("nombres", "apellidos", "rol")):
                    continue
                limpios.append(p)
            autor["familiares_destacados"] = limpios

        # Corregir imagen_autor y audio_voz
        if "imagen_autor" in autor:
            autor["imagen_autor"] = extraer_string_de_multimedia(autor["imagen_autor"])
        if "audio_voz" in autor:
            autor["audio_voz"] = extraer_string_de_multimedia(autor["audio_voz"])

        # Nulls en opcionales string → None / default
        for opt_key in ("seudonimo", "tematica_principal", "contexto_vivio", "fecha_nacimiento", "fecha_fallecimiento"):
            if opt_key in autor and autor[opt_key] is None:
                pass  # Optional[str] acepta None
        # Campos required string nunca null
        if autor.get("sexo") is None:
            completar_sexo_autor(autor)
        if autor.get("genero_principal") is None:
            autor["genero_principal"] = "desconocido"

        # Corregir multimedia del autor
        mult = autor.get("multimedia")
        if isinstance(mult, list):
            autor["multimedia"] = [m for item in mult if item and (m := normalizar_multimedia(item))]
        elif isinstance(mult, dict):
            m = normalizar_multimedia(mult)
            autor["multimedia"] = [m] if m else []

        # Corregir obras del autor
        obras = autor.get("obras")
        if isinstance(obras, list):
            autor["obras"] = [_sanear_obra_dict(o) for o in obras if isinstance(o, dict)]
        elif isinstance(obras, dict):
            autor["obras"] = [_sanear_obra_dict(obras)]

        # Corregir críticas del autor
        criticas = autor.get("criticas")
        if isinstance(criticas, list):
            for c in criticas:
                if isinstance(c, dict):
                    if "nombre" in c and "titulo" not in c:
                        c["titulo"] = c.pop("nombre")
                    if "nombres" in c and "titulo" not in c:
                        c["titulo"] = c.pop("nombres")
                    # Campos requeridos para Crítica
                    if "tipo" not in c or not c["tipo"]:
                        c["tipo"] = "reseña"
                    if "autor" not in c or not c["autor"]:
                        c["autor"] = "desconocido"
                    if "titulo" not in c or not c["titulo"]:
                        c["titulo"] = "sin título"
                    if "fecha_publicacion" not in c or c["fecha_publicacion"] is None:
                        c["fecha_publicacion"] = "desconocida"
                    else:
                        c["fecha_publicacion"] = str(c["fecha_publicacion"])
                    if "referencia_bibliografica" not in c or not c["referencia_bibliografica"]:
                        c["referencia_bibliografica"] = "no disponible"

    # Corregir agrupaciones
    agrupaciones = data.get("agrupaciones")
    if isinstance(agrupaciones, list):
        for ag in agrupaciones:
            if isinstance(ag, dict):
                if "nombres" in ag and "nombre" not in ag:
                    ag["nombre"] = ag.pop("nombres")
                if "titulo" in ag and "nombre" not in ag:
                    ag["nombre"] = ag.pop("titulo")
                if "nombre" not in ag or not ag["nombre"]:
                    ag["nombre"] = "agrupación sin nombre"
                if "lugar_encuentros" in ag:
                    ag["lugar_encuentros"] = normalizar_lugar(ag["lugar_encuentros"])
                for f_key in ["fecha_inicio", "fecha_culminacion"]:
                    if f_key in ag and ag[f_key] is not None:
                        ag[f_key] = str(ag[f_key])
                # Corregir integrantes
                ints = ag.get("integrantes")
                if isinstance(ints, list):
                    ag["integrantes"] = [normalizar_persona(i) for i in ints if i]

    # Corregir revistas
    revistas = data.get("revistas")
    if isinstance(revistas, list):
        for r in revistas:
            if isinstance(r, dict):
                if "nombre" in r and "titulo" not in r:
                    r["titulo"] = r.pop("nombre")
                if "nombres" in r and "titulo" not in r:
                    r["titulo"] = r.pop("nombres")
                if "titulo" not in r or not r["titulo"]:
                    r["titulo"] = "revista sin título"
                if "lugar_publicacion" in r:
                    r["lugar_publicacion"] = normalizar_lugar(r["lugar_publicacion"])
                if "fecha_primer_numero" in r and r["fecha_primer_numero"] is not None:
                    r["fecha_primer_numero"] = str(r["fecha_primer_numero"])
                if "fecha_ultimo_numero" in r and r["fecha_ultimo_numero"] is not None:
                    r["fecha_ultimo_numero"] = str(r["fecha_ultimo_numero"])
                if isinstance(r.get("secciones"), list):
                    r["secciones"] = ", ".join(str(s) for s in r["secciones"])
                # Corregir creadores
                creads = r.get("creadores")
                if isinstance(creads, list):
                    r["creadores"] = [normalizar_persona(cr) for cr in creads if cr]

    # Corregir antologias
    antologias = data.get("antologias")
    if isinstance(antologias, list):
        for an in antologias:
            if isinstance(an, dict):
                if "nombre" in an and "titulo" not in an:
                    an["titulo"] = an.pop("nombre")
                if "nombres" in an and "titulo" not in an:
                    an["titulo"] = an.pop("nombres")
                if "titulo" not in an or not an["titulo"]:
                    an["titulo"] = "antología sin título"
                if "genero" not in an or not an["genero"]:
                    an["genero"] = "desconocido"
                if "fecha_publicacion" not in an or not an["fecha_publicacion"]:
                    an["fecha_publicacion"] = "desconocida"
                else:
                    an["fecha_publicacion"] = str(an["fecha_publicacion"])
                if "lugar_publicacion" in an:
                    an["lugar_publicacion"] = normalizar_lugar(an["lugar_publicacion"])

    # Corregir mitos y leyendas
    mitos_leyendas = data.get("mitos_leyendas")
    if isinstance(mitos_leyendas, list):
        for ml in mitos_leyendas:
            if isinstance(ml, dict):
                if "nombre" in ml and "titulo" not in ml:
                    ml["titulo"] = ml.pop("nombre")
                if "nombres" in ml and "titulo" not in ml:
                    ml["titulo"] = ml.pop("nombres")
                if "titulo" not in ml or not ml["titulo"]:
                    ml["titulo"] = "mito sin título"
                if "comunidad_creadora" not in ml or not ml["comunidad_creadora"]:
                    ml["comunidad_creadora"] = "desconocida"
                if "idioma_original" not in ml or not ml["idioma_original"]:
                    ml["idioma_original"] = "español"
                if "tema_principal" not in ml or not ml["tema_principal"]:
                    ml["tema_principal"] = "desconocido"
                if "lugar_difusion" in ml:
                    ml["lugar_difusion"] = normalizar_lugar(ml["lugar_difusion"])

    # Mover obras de la raíz al autor (no en fichas de revista: el campo Obra es multimedia)
    es_revista = bool(data.get("revistas")) or "revista" in data
    for key in ["obra", "obras"]:
        if key in data and es_revista:
            data.pop(key, None)
            continue
        if key in data:
            val = data.pop(key)
            if isinstance(val, dict):
                val = [val]
            if isinstance(val, list) and isinstance(autor, dict):
                existentes = autor.get("obras") if isinstance(autor.get("obras"), list) else []
                nuevas = [_sanear_obra_dict(o) for o in val if isinstance(o, dict)]
                autor["obras"] = existentes + nuevas

    for key in ["critica", "criticas"]:
        if key in data:
            val = data.pop(key)
            if isinstance(val, dict):
                val = [val]
            if isinstance(val, list):
                if isinstance(autor, dict) and not autor.get("criticas"):
                    for c in val:
                        if isinstance(c, dict):
                            if "nombre" in c and "titulo" not in c:
                                c["titulo"] = c.pop("nombre")
                            if "nombres" in c and "titulo" not in c:
                                c["titulo"] = c.pop("nombres")
                            if "tipo" not in c or not c["tipo"]:
                                c["tipo"] = "reseña"
                            if "autor" not in c or not c["autor"]:
                                c["autor"] = "desconocido"
                            if "titulo" not in c or not c["titulo"]:
                                c["titulo"] = "sin título"
                            if "fecha_publicacion" not in c or c["fecha_publicacion"] is None:
                                c["fecha_publicacion"] = "desconocida"
                            else:
                                c["fecha_publicacion"] = str(c["fecha_publicacion"])
                            if "referencia_bibliografica" not in c or not c["referencia_bibliografica"]:
                                c["referencia_bibliografica"] = "no disponible"
                    autor["criticas"] = val

    # Revistas / mitos: texto_completo mal tipado
    for rev in data.get("revistas") or []:
        if isinstance(rev, dict):
            _sanear_texto_completo_entidad(rev)
    for mito in data.get("mitos_leyendas") or []:
        if isinstance(mito, dict):
            _sanear_texto_completo_entidad(mito)

    if "multimedia" in data:
        val = data.pop("multimedia")
        if isinstance(val, dict):
            val = [val]
        if isinstance(val, list):
            if isinstance(autor, dict) and not autor.get("multimedia"):
                autor["multimedia"] = [m for item in val if item and (m := normalizar_multimedia(item))]
    return data


def _extraccion_insuficiente(ficha: FichaLiterariaSchema) -> bool:
    """True si el LLM no extrajo datos útiles (solo defaults)."""
    if ficha.mitos_leyendas and any(getattr(m, "titulo", None) for m in ficha.mitos_leyendas):
        return False
    if ficha.revistas or ficha.agrupaciones or ficha.antologias:
        return False
    autor = ficha.autor
    if autor is None:
        # Ficha sin autor (mito/leyenda): ya validamos que no hay mitos_leyendas
        # con título arriba, y no hay revistas/agrupaciones/antologías.
        return True
    sin_autor = (
        getattr(autor, "nombres", "") == "desconocido"
        and getattr(autor, "apellidos", "") == "desconocido"
    )
    sin_contenido = (
        not ficha.mitos_leyendas
        and not autor.obras
        and not autor.criticas
    )
    return sin_autor and sin_contenido


def _completar_campos_autor(ficha: FichaLiterariaSchema, texto: str) -> FichaLiterariaSchema:
    """Rellena perfil literario y resumen si faltan (LLM o parser parcial)."""
    if es_ficha_mitos(texto) or es_ficha_revista(texto):
        return ficha

    autor = ficha.autor
    if autor is None:
        return ficha
    perfil = extraer_perfil_literario(texto)

    if perfil.get("genero_principal") and (
        not autor.genero_principal or autor.genero_principal == "desconocido"
    ):
        autor.genero_principal = perfil["genero_principal"]
    if perfil.get("tematica_principal") and not autor.tematica_principal:
        autor.tematica_principal = perfil["tematica_principal"]
    if perfil.get("contexto_vivio") and not autor.contexto_vivio:
        autor.contexto_vivio = perfil["contexto_vivio"]
    if perfil.get("seudonimo") and not autor.seudonimo:
        autor.seudonimo = perfil["seudonimo"]

    if not autor.actividad_relevante or len(autor.actividad_relevante) < 200:
        actividad = extraer_actividad_relevante(texto)
        if actividad and (not autor.actividad_relevante or len(actividad) > len(autor.actividad_relevante)):
            autor.actividad_relevante = actividad
    elif autor.actividad_relevante:
        autor.actividad_relevante = normalizar_texto_plano(autor.actividad_relevante)

    from src.ingestion.schemas import Lugar
    for attr in ("lugar_nacimiento", "lugar_fallecimiento"):
        lug = getattr(autor, attr, None)
        if not lug:
            continue
        data = lug.model_dump() if hasattr(lug, "model_dump") else dict(lug)
        if data.get("pais"):
            continue
        completado = completar_pais_en_lugar(data)
        if completado and completado.get("pais"):
            setattr(autor, attr, Lugar(**completado))

    autor.sexo = resolver_sexo(autor.nombres, autor.apellidos, autor.sexo)
    autor.text = generar_resumen_autor(autor)

    return ficha


def _finalizar_ficha(ficha: FichaLiterariaSchema, texto_ficha: str) -> FichaLiterariaSchema:
    """Post-procesa la ficha: enriquece revistas y completa campos de autor."""
    ficha = _completar_campos_autor(ficha, texto_ficha)
    return _enriquecer_revistas_desde_texto(ficha, texto_ficha)


def _recuperar_ficha_desde_error(err_msg: str, texto_ficha: str) -> FichaLiterariaSchema | None:
    """Intenta parsear JSON embebido en mensajes de error del LLM."""
    start_idx = err_msg.find('{"autor"')
    if start_idx == -1:
        start_idx = err_msg.find('{"')
    if start_idx == -1:
        return None

    raw_text = err_msg[start_idx:]
    got_idx = raw_text.find(". Got:")
    if got_idx != -1:
        raw_text = raw_text[:got_idx]

    try:
        start = raw_text.find("{")
        end = raw_text.rfind("}")
        if start == -1 or end == -1:
            return None
        data = json.loads(raw_text[start : end + 1])
        data = normalizar_json_antes_de_pydantic(data)
        ficha = FichaLiterariaSchema(**data)
        if _extraccion_insuficiente(ficha):
            return None
        return _finalizar_ficha(ficha, texto_ficha)
    except Exception:
        return None


def _aplicar_parser_mitos(texto_ficha: str) -> FichaLiterariaSchema | None:
    """Fallback determinístico para plantillas de mitos y leyendas."""
    parsed = parsear_ficha_mitos_desde_texto(texto_ficha)
    if not parsed:
        return None
    print("    -> Usando parser determinístico de Mitos y Leyendas...")
    data = normalizar_json_antes_de_pydantic(parsed)
    return FichaLiterariaSchema(**data)


def _aplicar_parser_autor(texto_ficha: str) -> FichaLiterariaSchema | None:
    """Fallback determinístico para plantillas Word de autor."""
    parsed = parsear_ficha_autor_desde_texto(texto_ficha)
    if not parsed:
        return None
    print("    -> Usando parser determinístico de ficha de Autor...")
    data = normalizar_json_antes_de_pydantic(parsed)
    return FichaLiterariaSchema(**data)


def _aplicar_parser_revista(texto_ficha: str) -> FichaLiterariaSchema | None:
    """Fallback determinístico para plantillas Word de revista."""
    parsed = parsear_ficha_revista_desde_texto(texto_ficha)
    if not parsed:
        return None
    print("    -> Usando parser determinístico de ficha de Revista...")
    data = normalizar_json_antes_de_pydantic(parsed)
    return FichaLiterariaSchema(**data)


def _aplicar_parser_narrativo(texto_ficha: str) -> FichaLiterariaSchema | None:
    """Fallback determinístico para biografías en prosa (Wikipedia, etc.)."""
    parsed = parsear_ficha_narrativa_desde_texto(texto_ficha)
    if not parsed:
        return None
    print("    -> Usando parser determinístico de ficha narrativa...")
    data = normalizar_json_antes_de_pydantic(parsed)
    return FichaLiterariaSchema(**data)


def _enriquecer_revistas_desde_texto(ficha: FichaLiterariaSchema, texto: str) -> FichaLiterariaSchema:
    """Añade revistas detectadas en el texto si el LLM no las extrajo."""
    if es_ficha_mitos(texto) or es_ficha_revista(texto):
        return ficha
    nuevas = extraer_revistas_del_texto(texto)
    if not nuevas:
        return ficha
    from src.ingestion.schemas import RevistaSchema
    existentes = [r.model_dump() if hasattr(r, "model_dump") else r for r in ficha.revistas]
    fusionadas = fusionar_revistas(existentes, nuevas)
    for r in fusionadas:
        if isinstance(r.get("lugar_publicacion"), str):
            r["lugar_publicacion"] = normalizar_lugar(r["lugar_publicacion"])
    ficha.revistas = [RevistaSchema(**r) for r in fusionadas]
    return ficha


def extraer_json_de_ficha(texto_ficha: str, modelo: str | None = None) -> FichaLiterariaSchema:
    """
    Envía el texto crudo a Ollama y fuerza una respuesta estructurada en JSON.

    Extrae información completa incluyendo:
    - Datos biográficos del autor (nombres, apellidos, fechas, lugares desglosados)
    - Multimedia (imágenes, audio, videos)
    - Relaciones (obras, críticas, agrupaciones, revistas, antologías, mitos/leyendas)

    El sistema-prompt incluye el mapeo semántico completo (field_mapping.py) para
    que el LLM traduzca correctamente los campos del Word al schema de Pydantic.

    Args:
        modelo: nombre del modelo Ollama a usar (ej. "llama3", "qwen2.5:3b").
            Si es None, usa Config.OLLAMA_MODEL.
    """

    # Fichas de mitos/leyendas: parser determinístico primero (evita LLM y sección Crítica)
    if es_ficha_mitos(texto_ficha):
        ficha_mito = _aplicar_parser_mitos(texto_ficha)
        if ficha_mito:
            return _finalizar_ficha(ficha_mito, texto_ficha)

    # Fichas de revista con plantilla Word
    if es_ficha_revista(texto_ficha):
        ficha_revista = _aplicar_parser_revista(texto_ficha)
        if ficha_revista:
            return _finalizar_ficha(ficha_revista, texto_ficha)

    # Fichas de autor con plantilla Word: parser determinístico primero
    if es_ficha_autor(texto_ficha):
        ficha_autor = _aplicar_parser_autor(texto_ficha)
        if ficha_autor:
            return _finalizar_ficha(ficha_autor, texto_ficha)

    if es_ficha_narrativa(texto_ficha):
        ficha_narrativa = _aplicar_parser_narrativo(texto_ficha)
        if ficha_narrativa:
            return _finalizar_ficha(ficha_narrativa, texto_ficha)

    # 1. Obtener el bloque de mapeo semántico Word → schema
    mapping_block = get_prompt_mapping_block()

    # 2. Crear el Prompt con el mapeo inyectado en el system-prompt
    system_prompt = f"""Eres un experto analista literario e historiador cultural.
Tu tarea es extraer información del texto y estructurarla exactamente como se te pide.
Debes responder estrictamente en formato JSON válido.

{mapping_block}

REGLAS DE EXTRACCIÓN LITERAL Y PREVENCIÓN DE PÉRDIDAS (CRÍTICAS):
- TÍTULOS Y NOMBRES EXACTOS: Extrae los títulos de las obras, críticas, revistas y nombres de personas EXACTAMENTE como aparecen en el texto original, carácter por carácter. No parafrasees, resumas ni corrijas los títulos, ya que el sistema realiza validaciones cruzadas literales y descartará cualquier título alterado.
- EXTRAE SIN OMISIONES: No omitas ningún libro, obra, artículo de crítica, revista o antología que se mencione en la ficha. Todos los elementos deben incluirse.
- MULTIMEDIA Y ARCHIVOS: Si en alguna parte del texto se mencionan nombres de archivos de imagen (.jpg, .png), audio (.mp3) o documentos (.pdf) de descarga, regístralos obligatoriamente en la lista de `multimedia` o en los campos correspondientes (`imagen_autor`, `audio_voz`, etc.).

REGLAS GENERALES:
- Nombres y apellidos: Separa en campos `nombres` y `apellidos` (NO uses nombre_completo para rellenar)
- Lugares: Desglosa en ciudad, municipio, estado, pais (cada uno Optional). Si el texto solo da ciudad, pon ciudad y deja el resto en null
- Fechas: Formato YYYY o YYYY-MM-DD; usar null si no aparece en el texto
- Multimedia: Incluir enlace (URL o ruta), tipo (imagen|audio|video|pdf), restriccion (público|privado|restringido)
- Listas vacías: Si no hay críticas/obras/agrupaciones/etc, devolver []
- NO inventar datos: No alucines valores que no estén en el texto
- Campos opcionales: Solo rellenar si el dato aparece explícitamente en el texto
- Sección activa: Identifica si el texto describe un Autor, Obra, Crítica, Agrupación, Revista, Antología o Mito/Leyenda

INSTRUCCIONES ESPECIALES para campos críticos:
- `autor.actividad_relevante`: Extrae TODO el texto que describe estudios, cargos públicos, profesiones, lugares y periodos del autor (debe ser un texto plano continuo, NO una lista)
- `autor.contexto_vivio`: Extrae de forma literal el texto asociado a la etiqueta "Contexto en que vivió:" (por ejemplo: "Municipio Heres, segunda mitad del siglo XIX.") y asígnalo a este campo. No lo dejes en null si existe esta sección en la ficha.
- `autor.genero_principal`: Asigna aquí el género principal cultivado por el autor (ej: "novela", "poesía"). Asegúrate de usar exactamente la clave `genero_principal` en el JSON.
- `autor.imagen_autor`: Extrae la ruta o URL del archivo .jpg de la foto del autor
- `autor.audio_voz`: Extrae la ruta o URL del archivo .mp3 de la voz del autor
- `critica.referencia_bibliografica`: Extrae el LUGAR DE PUBLICACIÓN de la crítica (editorial, revista, URL donde apareció)
- `critica.autor`: Es el CRÍTICO o investigador que escribió la reseña, NO el autor literario del que se habla
- `agrupacion.caracteristica_general`: Extrae la tendencia literaria, ideología o características generales del grupo
- `autor.familiares_destacados`: Lista de familiares; cada uno con nombres, apellidos y rol (padre, madre, hijo/a, hermano/a, etc.)
- `agrupacion.integrantes`: Lista de miembros; cada uno con nombres, apellidos y rol (fundador, integrante, etc.)
- `revista.creadores`: Lista de personas; cada uno con nombres, apellidos y rol (director, editor, etc.)"""

    prompt = ChatPromptTemplate.from_messages([
        ("system", system_prompt),
        ("human", "Extrae la información de esta ficha literaria:\n\n{texto}")
    ])

    # 3. Configurar el modelo (Temperatura 0 para evitar alucinaciones)
    llm = ChatOllama(
        base_url=Config.OLLAMA_BASE_URL,
        model=modelo or Config.OLLAMA_MODEL,
        temperature=0
    )

    # Intentar con json_mode (mucho más robusto para modelos locales como Qwen/Llama)
    try:
        llm_estructurado = llm.with_structured_output(FichaLiterariaSchema, method="json_mode")
        cadena = prompt | llm_estructurado
        resultado = cadena.invoke({"texto": texto_ficha})
        if _extraccion_insuficiente(resultado) and es_ficha_mitos(texto_ficha):
            fallback = _aplicar_parser_mitos(texto_ficha)
            if fallback:
                return _finalizar_ficha(fallback, texto_ficha)
        # Fichas de mito/leyenda: descartar cualquier autor inventado por el LLM.
        # La entidad principal es el mito; un autor placeholder genera un nodo
        # Autor falso en Neo4j.
        if es_ficha_mitos(texto_ficha) and resultado.mitos_leyendas:
            resultado.autor = None
        return _finalizar_ficha(resultado, texto_ficha)
    except Exception as e:
        print(f"⚠️  Fallo la extracción estructurada nativa con json_mode: {e}")
        
        # Intentar recuperar el JSON generado de la excepción para no repetir la llamada al LLM
        print("    -> Intentando recuperar y normalizar JSON desde la salida previa...")
        ficha_recuperada = _recuperar_ficha_desde_error(str(e), texto_ficha)
        if ficha_recuperada:
            return ficha_recuperada
        print("    -> JSON recuperado sin datos útiles; se intentará otro fallback...")
        
        print("    -> Iniciando fallback de extracción y parseo manual de JSON...")
        try:
            # Re-invocar de forma estándar y forzar JSON en las instrucciones
            system_prompt_fallback = system_prompt + "\nDebes responder UNICAMENTE con un objeto JSON válido que cumpla estrictamente con el esquema solicitado. No agregues texto adicional ni explicaciones."
            prompt_fallback = ChatPromptTemplate.from_messages([
                ("system", system_prompt_fallback),
                ("human", "Extrae la información de esta ficha literaria:\n\n{texto}")
            ])
            cadena_fallback = prompt_fallback | llm
            raw_response = cadena_fallback.invoke({"texto": texto_ficha})
            
            raw_text = raw_response.content if hasattr(raw_response, "content") else str(raw_response)
            
            # Buscar formato markdown ```json ... ```
            match = re.search(r"```json\s*(.*?)\s*```", raw_text, re.DOTALL)
            if match:
                json_str = match.group(1)
            else:
                # Buscar entre el primer { y el último }
                start = raw_text.find("{")
                end = raw_text.rfind("}")
                if start != -1 and end != -1:
                    json_str = raw_text[start:end+1]
                else:
                    json_str = raw_text
            
            data = json.loads(json_str)
            # Saneamiento de datos antes de Pydantic
            data = normalizar_json_antes_de_pydantic(data)
            
            ficha_fallback = FichaLiterariaSchema(**data)
            if not _extraccion_insuficiente(ficha_fallback):
                return _finalizar_ficha(ficha_fallback, texto_ficha)
        except Exception as e_inner:
            print(f"❌ Falló el fallback de extracción manual: {e_inner}")
            # Si el fallback devolvió el mismo JSON alternativo en el error, intentar recuperarlo
            recuperada = _recuperar_ficha_desde_error(str(e_inner), texto_ficha)
            if recuperada:
                return recuperada

        if es_ficha_mitos(texto_ficha):
            ficha_mito = _aplicar_parser_mitos(texto_ficha)
            if ficha_mito:
                return _finalizar_ficha(ficha_mito, texto_ficha)

        if es_ficha_autor(texto_ficha):
            ficha_autor = _aplicar_parser_autor(texto_ficha)
            if ficha_autor:
                return _finalizar_ficha(ficha_autor, texto_ficha)

        if es_ficha_revista(texto_ficha):
            ficha_revista = _aplicar_parser_revista(texto_ficha)
            if ficha_revista:
                return _finalizar_ficha(ficha_revista, texto_ficha)

        if es_ficha_narrativa(texto_ficha):
            ficha_narrativa = _aplicar_parser_narrativo(texto_ficha)
            if ficha_narrativa:
                return _finalizar_ficha(ficha_narrativa, texto_ficha)

        recuperada = _recuperar_ficha_desde_error(str(e), texto_ficha)
        if recuperada:
            return recuperada

        raise e
