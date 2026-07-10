"""
Fusiona varias fichas literarias (una por archivo de un mismo grupo) en una sola.

Se usa cuando el usuario sube varios archivos que pertenecen a la misma entidad
(ej. biografía + foto + crítica del mismo autor) y deben terminar en una única
ficha en vez de una ficha por archivo.

Reglas de fusión (explícitas, sin heurísticas ocultas):
- Escalares del autor: gana el primer valor no vacío; si dos archivos aportan
  valores distintos y no vacíos, se registra un CONFLICTO (no se descarta en
  silencio) y gana el primero en orden de llegada.
- Textos largos (biografía, contexto): gana el texto más largo/completo.
- Listas (obras, críticas, revistas, mitos, agrupaciones, antologías, chunks):
  se concatenan y deduplican por una clave natural (título normalizado).
- Multimedia: los archivos de imagen/audio/video del grupo se adjuntan al
  autor sin pisar la multimedia ya detectada por la extracción de texto.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from src.ingestion.autor_utils import generar_resumen_autor, normalizar_texto_plano
from src.ingestion.schemas import AutorSchema, FichaLiterariaSchema, Multimedia

VALORES_VACIOS = {"", "desconocido", "desconocida", "n/a", "na", "sin dato", "sin datos"}

CAMPOS_ESCALARES_AUTOR = [
    "nombres",
    "apellidos",
    "nombre_completo",
    "sexo",
    "seudonimo",
    "fecha_nacimiento",
    "fecha_fallecimiento",
    "genero_principal",
    "tematica_principal",
    "imagen_autor",
    "audio_voz",
]

CAMPOS_TEXTO_LARGO_AUTOR = ["actividad_relevante", "contexto_vivio"]

CAMPOS_LUGAR_AUTOR = ["lugar_nacimiento", "lugar_fallecimiento"]

EXTENSIONES_MULTIMEDIA = {
    "imagen": {"jpg", "jpeg", "png", "gif", "webp", "bmp"},
    "audio": {"mp3", "wav", "ogg", "m4a"},
    "video": {"mp4", "mov", "avi", "mkv", "webm"},
    "pdf": {"pdf"},
}


@dataclass
class Conflicto:
    """Un campo escalar donde dos archivos del grupo aportaron valores distintos."""

    campo: str
    valores: list[dict[str, str]]  # [{"valor": ..., "origen": nombre_archivo}, ...]

    def to_dict(self) -> dict:
        return {"campo": self.campo, "valores": self.valores}


@dataclass
class ResultadoFusion:
    ficha: FichaLiterariaSchema
    conflictos: list[Conflicto] = field(default_factory=list)
    archivos_procesados: list[str] = field(default_factory=list)
    archivos_fallidos: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ficha": self.ficha.model_dump(exclude_none=True),
            "conflictos": [c.to_dict() for c in self.conflictos],
            "archivos_procesados": self.archivos_procesados,
            "archivos_fallidos": self.archivos_fallidos,
        }


def _dice_sim(a: str, b: str) -> float:
    """Coeficiente de similitud de Dice entre dos cadenas usando bigramas de caracteres."""
    if not a or not b:
        return 0.0
    bg_a = {a[i : i + 2] for i in range(len(a) - 1)}
    bg_b = {b[i : i + 2] for i in range(len(b) - 1)}
    if not bg_a or not bg_b:
        return 1.0 if a == b else 0.0
    return 2 * len(bg_a & bg_b) / (len(bg_a) + len(bg_b))


def _normalizar_para_match(nombre: str) -> str:
    """Normaliza texto para comparación: sin extensión, sin puntuación, minúsculas."""
    import re
    import os

    nombre = os.path.splitext(nombre)[0]  # quitar extensión de archivo
    nombre = re.sub(r"[^a-záéíóúñüA-ZÁÉÍÓÚÑÜ0-9\s]", " ", nombre)
    return normalizar_texto_plano(nombre).lower()


# Umbral mínimo de similitud Dice para considerar que un archivo multimedia
# corresponde a una obra o revista específica en vez del autor general.
_UMBRAL_MATCH_MULTIMEDIA = 0.45


def es_valor_vacio(valor: Any) -> bool:
    if valor is None:
        return True
    if isinstance(valor, str):
        return valor.strip().lower() in VALORES_VACIOS
    if isinstance(valor, (list, dict)):
        return len(valor) == 0
    return False


def tipo_multimedia_por_extension(nombre_archivo: str) -> str:
    """Infiere el tipo de multimedia (imagen/audio/video/pdf) por la extensión."""
    ext = nombre_archivo.lower().rsplit(".", 1)[-1] if "." in nombre_archivo else ""
    for tipo, extensiones in EXTENSIONES_MULTIMEDIA.items():
        if ext in extensiones:
            return tipo
    return "otro"


def _clave_titulo(obj: Any, campo: str = "titulo") -> str:
    valor = getattr(obj, campo, None)
    return normalizar_texto_plano(str(valor or "")).lower()


def _clave_critica(critica: Any) -> str:
    return normalizar_texto_plano(f"{critica.autor} {critica.titulo}").lower()


def _dedupe_lista(lista_actual: list, lista_nueva: list, clave_fn: Callable[[Any], str]) -> list:
    """Concatena dos listas evitando duplicados por clave natural (ignora claves vacías)."""
    vistos = {clave_fn(x) for x in lista_actual if clave_fn(x)}
    resultado = list(lista_actual)
    for item in lista_nueva:
        clave = clave_fn(item)
        if not clave or clave not in vistos:
            resultado.append(item)
            if clave:
                vistos.add(clave)
    return resultado


def _fusionar_escalar(
    campo: str,
    valor_actual: Any,
    valor_nuevo: Any,
    origen_actual: str,
    origen_nuevo: str,
    conflictos: list[Conflicto],
) -> Any:
    if es_valor_vacio(valor_actual):
        return valor_nuevo
    if es_valor_vacio(valor_nuevo):
        return valor_actual
    if str(valor_actual).strip().lower() == str(valor_nuevo).strip().lower():
        return valor_actual
    # Ambos archivos aportan valores distintos: se registra el conflicto, gana el primero.
    conflictos.append(
        Conflicto(
            campo=f"autor.{campo}",
            valores=[
                {"valor": str(valor_actual), "origen": origen_actual},
                {"valor": str(valor_nuevo), "origen": origen_nuevo},
            ],
        )
    )
    return valor_actual


def _fusionar_texto_largo(valor_actual: Optional[str], valor_nuevo: Optional[str]) -> Optional[str]:
    actual = valor_actual or ""
    nuevo = valor_nuevo or ""
    return valor_actual if len(actual) >= len(nuevo) else valor_nuevo


def fusionar_fichas(fichas_con_origen: list[tuple[str, FichaLiterariaSchema]]) -> ResultadoFusion:
    """
    Fusiona una lista de (nombre_archivo, ficha_extraida) en una sola ficha.

    Requiere al menos un elemento. Si solo hay uno, se devuelve tal cual
    (comportamiento equivalente a "un archivo = una ficha").
    """
    if not fichas_con_origen:
        raise ValueError("fusionar_fichas requiere al menos una ficha")

    conflictos: list[Conflicto] = []
    archivos_procesados = [nombre for nombre, _ in fichas_con_origen]

    nombre_base, ficha_base = fichas_con_origen[0]
    tiene_autor = ficha_base.autor is not None
    autor_data = ficha_base.autor.model_dump() if tiene_autor else None
    origen_por_campo = {campo: nombre_base for campo in CAMPOS_ESCALARES_AUTOR} if tiene_autor else {}

    obras = list(ficha_base.autor.obras) if tiene_autor else []
    criticas = list(ficha_base.autor.criticas) if tiene_autor else []
    multimedia = list(ficha_base.autor.multimedia) if tiene_autor else []
    revistas = list(ficha_base.revistas)
    agrupaciones = list(ficha_base.agrupaciones)
    antologias = list(ficha_base.antologias)
    mitos = list(ficha_base.mitos_leyendas)
    chunks = list(ficha_base.chunks)

    for nombre_archivo, ficha in fichas_con_origen[1:]:
        ficha_tiene_autor = ficha.autor is not None
        autor_nuevo = ficha.autor.model_dump() if ficha_tiene_autor else {}

        # Si la ficha base no tenía autor pero esta sí (o viceversa), no
        # forzamos autor: prevalece la entidad principal de la ficha base.
        if tiene_autor and ficha_tiene_autor:
            for campo in CAMPOS_ESCALARES_AUTOR:
                valor_actual = autor_data.get(campo)
                valor_nuevo = autor_nuevo.get(campo)
                era_vacio = es_valor_vacio(valor_actual)
                autor_data[campo] = _fusionar_escalar(
                    campo,
                    valor_actual,
                    valor_nuevo,
                    origen_por_campo.get(campo, nombre_base),
                    nombre_archivo,
                    conflictos,
                )
                if era_vacio and not es_valor_vacio(valor_nuevo):
                    origen_por_campo[campo] = nombre_archivo

            for campo in CAMPOS_TEXTO_LARGO_AUTOR:
                autor_data[campo] = _fusionar_texto_largo(autor_data.get(campo), autor_nuevo.get(campo))

            for campo in CAMPOS_LUGAR_AUTOR:
                if es_valor_vacio(autor_data.get(campo)) and not es_valor_vacio(autor_nuevo.get(campo)):
                    autor_data[campo] = autor_nuevo.get(campo)

            obras = _dedupe_lista(obras, ficha.autor.obras, _clave_titulo)
            criticas = _dedupe_lista(criticas, ficha.autor.criticas, _clave_critica)
            multimedia = _dedupe_lista(multimedia, ficha.autor.multimedia, lambda m: m.enlace)

        revistas = _dedupe_lista(revistas, ficha.revistas, _clave_titulo)
        agrupaciones = _dedupe_lista(agrupaciones, ficha.agrupaciones, lambda a: _clave_titulo(a, "nombre"))
        antologias = _dedupe_lista(antologias, ficha.antologias, _clave_titulo)
        mitos = _dedupe_lista(mitos, ficha.mitos_leyendas, _clave_titulo)
        chunks = chunks + list(ficha.chunks)

    autor_final = None
    if tiene_autor and autor_data is not None:
        autor_data["obras"] = obras
        autor_data["criticas"] = criticas
        autor_data["multimedia"] = multimedia
        autor_data["text"] = generar_resumen_autor(autor_data)
        autor_final = AutorSchema(**autor_data)

    ficha_fusionada = FichaLiterariaSchema(
        autor=autor_final,
        revistas=revistas,
        agrupaciones=agrupaciones,
        antologias=antologias,
        mitos_leyendas=mitos,
        chunks=chunks,
    )

    return ResultadoFusion(
        ficha=ficha_fusionada,
        conflictos=conflictos,
        archivos_procesados=archivos_procesados,
    )


def adjuntar_multimedia(ficha: FichaLiterariaSchema, archivos: list[dict]) -> FichaLiterariaSchema:
    """
    Adjunta archivos multimedia del grupo (fotos, audio, video) a la ficha ya
    extraída/fusionada, sin duplicar los que ya venían del texto.

    Estrategia de asignación (por orden de prioridad):
    1. Comparar el nombre del archivo contra títulos de obras/revistas/antologías
       usando el coeficiente de similitud de Dice (umbral 0.45). Si hay match,
       el archivo va a esa entidad específica.
    2. Si no hay match, el archivo va al autor (o al primer mito/revista si no hay autor).

    Cada item puede incluir `enlace` (URL estable) y `doc_id` (DocumentoPDF V2).
    """
    def _media_from_item(item: dict) -> Multimedia:
        nombre = item["nombre"]
        tipo = item.get("tipo") or tipo_multimedia_por_extension(nombre)
        enlace = item.get("enlace") or nombre
        return Multimedia(
            enlace=enlace,
            tipo=tipo,
            doc_id=item.get("doc_id"),
        )

    if ficha.autor is not None:
        # Construir tabla de candidatos (obra / revista / antologia) con título normalizado
        candidatos: list[tuple[str, Any]] = []
        for obra in ficha.autor.obras:
            candidatos.append((_normalizar_para_match(obra.titulo), obra))
        for revista in ficha.revistas:
            candidatos.append((_normalizar_para_match(revista.titulo), revista))
        for antologia in ficha.antologias:
            candidatos.append((_normalizar_para_match(antologia.titulo), antologia))

        existentes_autor = {m.enlace for m in ficha.autor.multimedia}

        for item in archivos:
            nombre = item["nombre"]
            enlace = item.get("enlace") or nombre
            if enlace in existentes_autor or nombre in existentes_autor:
                continue
            media = _media_from_item(item)

            # Intentar match con una entidad específica
            nombre_norm = _normalizar_para_match(nombre)
            mejor_score = 0.0
            mejor_entidad = None
            for titulo_norm, entidad in candidatos:
                score = _dice_sim(nombre_norm, titulo_norm)
                if score > mejor_score:
                    mejor_score = score
                    mejor_entidad = entidad

            if mejor_score >= _UMBRAL_MATCH_MULTIMEDIA and mejor_entidad is not None:
                existentes_entidad = {m.enlace for m in mejor_entidad.multimedia}
                if enlace not in existentes_entidad and nombre not in existentes_entidad:
                    mejor_entidad.multimedia.append(media)
            else:
                ficha.autor.multimedia.append(media)
                existentes_autor.add(enlace)

        return ficha

    # Ficha sin autor: adjuntar al primer mito/leyenda o revista disponible.
    destino_lista = None
    if ficha.mitos_leyendas:
        destino_lista = ficha.mitos_leyendas[0].multimedia
    elif ficha.revistas:
        destino_lista = ficha.revistas[0].multimedia
    if destino_lista is None:
        return ficha
    existentes = {m.enlace for m in destino_lista}
    nuevos = []
    for item in archivos:
        nombre = item["nombre"]
        enlace = item.get("enlace") or nombre
        if enlace in existentes or nombre in existentes:
            continue
        nuevos.append(_media_from_item(item))
    if nuevos:
        destino_lista.extend(nuevos)
    return ficha
