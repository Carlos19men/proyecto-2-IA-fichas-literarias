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
from src.ingestion.schemas import AutorSchema, FichaLiterariaSchema, Multimedia, ObraSchema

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


def _media_from_item(item: dict) -> Multimedia:
    nombre = item["nombre"]
    tipo = item.get("tipo") or tipo_multimedia_por_extension(nombre)
    media_id = item.get("media_id")
    enlace = item.get("enlace")
    if not enlace and media_id:
        from src.ingestion.media.utils import media_enlace

        enlace = media_enlace(media_id)
    if not enlace:
        enlace = nombre
    return Multimedia(
        enlace=enlace,
        tipo=tipo,
        doc_id=item.get("doc_id"),
        media_id=media_id,
        mime_type=item.get("mime_type"),
        width=item.get("width"),
        height=item.get("height"),
        nombre=nombre,
    )


def _append_media_unica(lista: list, media: Multimedia, nombre: str) -> bool:
    """Añade media si el enlace/nombre no está ya en la lista. Devuelve True si se añadió."""
    existentes = {m.enlace for m in lista}
    if media.enlace in existentes or nombre in existentes:
        return False
    lista.append(media)
    return True


def _encontrar_o_crear_obra(ficha: FichaLiterariaSchema, titulo: str) -> Any:
    """Localiza una obra por título normalizado o crea un stub mínimo bajo el autor."""
    if ficha.autor is None:
        return None
    titulo_norm = _normalizar_para_match(titulo)
    for obra in ficha.autor.obras:
        if _normalizar_para_match(obra.titulo) == titulo_norm:
            return obra
    # Match parcial Dice por si el LLM usó un título cercano
    mejor = None
    mejor_score = 0.0
    for obra in ficha.autor.obras:
        score = _dice_sim(titulo_norm, _normalizar_para_match(obra.titulo))
        if score > mejor_score:
            mejor_score = score
            mejor = obra
    if mejor is not None and mejor_score >= _UMBRAL_MATCH_MULTIMEDIA:
        return mejor
    stub = ObraSchema(
        titulo=titulo.replace("_", " ").strip() or titulo,
        genero="desconocido",
        fecha_publicacion="s/f",
        multimedia=[],
    )
    ficha.autor.obras.append(stub)
    return stub


def _lista_por_destino_nombrado(
    ficha: FichaLiterariaSchema,
    destino: str,
    titulo_destino: Optional[str],
) -> Optional[list]:
    """Resuelve lista de multimedia para destinos nombrados (mito/revista/antologia)."""
    titulo_norm = _normalizar_para_match(titulo_destino) if titulo_destino else ""

    if destino == "mito":
        if not ficha.mitos_leyendas:
            return None
        if titulo_norm:
            for mito in ficha.mitos_leyendas:
                if _normalizar_para_match(mito.titulo) == titulo_norm:
                    return mito.multimedia
        return ficha.mitos_leyendas[0].multimedia

    if destino == "revista":
        if not ficha.revistas:
            return None
        if titulo_norm:
            for revista in ficha.revistas:
                if _normalizar_para_match(revista.titulo) == titulo_norm:
                    return revista.multimedia
        return ficha.revistas[0].multimedia

    if destino == "antologia":
        if not ficha.antologias:
            return None
        if titulo_norm:
            for antologia in ficha.antologias:
                if _normalizar_para_match(antologia.titulo) == titulo_norm:
                    return antologia.multimedia
        return ficha.antologias[0].multimedia

    return None


def _candidatos_match_multimedia(ficha: FichaLiterariaSchema) -> list[tuple[str, Any]]:
    """Obras / revistas / antologías / mitos contra los que hacer Dice por nombre de archivo."""
    candidatos: list[tuple[str, Any]] = []
    if ficha.autor is not None:
        for obra in ficha.autor.obras:
            candidatos.append((_normalizar_para_match(obra.titulo), obra))
    for revista in ficha.revistas:
        candidatos.append((_normalizar_para_match(revista.titulo), revista))
    for antologia in ficha.antologias:
        candidatos.append((_normalizar_para_match(antologia.titulo), antologia))
    for mito in ficha.mitos_leyendas:
        candidatos.append((_normalizar_para_match(mito.titulo), mito))
    return candidatos


def _mejor_entidad_por_nombre(
    ficha: FichaLiterariaSchema,
    nombre_archivo: str,
) -> tuple[Optional[Any], float]:
    """Devuelve (entidad, score) con el mejor match Dice, o (None, 0)."""
    nombre_norm = _normalizar_para_match(nombre_archivo)
    if not nombre_norm:
        return None, 0.0
    mejor_score = 0.0
    mejor_entidad = None
    for titulo_norm, entidad in _candidatos_match_multimedia(ficha):
        score = _dice_sim(nombre_norm, titulo_norm)
        if score > mejor_score:
            mejor_score = score
            mejor_entidad = entidad
    if mejor_entidad is not None and mejor_score >= _UMBRAL_MATCH_MULTIMEDIA:
        return mejor_entidad, mejor_score
    return None, mejor_score


def adjuntar_multimedia(ficha: FichaLiterariaSchema, archivos: list[dict]) -> FichaLiterariaSchema:
    """
    Adjunta archivos multimedia del grupo a la ficha ya extraída/fusionada.

    Cada item puede incluir:
    - enlace / doc_id
    - destino: autor | obra | mito | revista | antologia | raiz
      (critica se ignora en v1 — sin schema)
    - titulo_destino: título de obra o entidad nombrada

    Prioridad:
    1. destino explícito obra/mito/revista/antologia (si es resoluble)
    2. destino autor/raiz: primero Dice por nombre de archivo vs entidades;
       solo si no hay match se cuelga en autor/raíz
    3. sin destino: Dice; si no hay match → raíz (autor o primer mito/revista)
    """
    DESTINOS_EXPLICITOS = {"autor", "obra", "mito", "revista", "antologia", "raiz"}

    for item in archivos:
        nombre = item["nombre"]
        enlace = item.get("enlace") or nombre
        media = _media_from_item(item)
        destino_raw = (item.get("destino") or "").strip().lower() or None
        titulo_destino = item.get("titulo_destino")

        # crítica / agrupación: sin schema en v1 — no fallar; caer a heurística
        if destino_raw == "critica":
            destino_raw = None

        if destino_raw in DESTINOS_EXPLICITOS:
            # Obra / mito / revista / antología con destino explícito
            if destino_raw == "obra" and titulo_destino and ficha.autor is not None:
                obra = _encontrar_o_crear_obra(ficha, str(titulo_destino))
                if obra is not None:
                    _append_media_unica(obra.multimedia, media, nombre)
                    continue
            if destino_raw in ("mito", "revista", "antologia"):
                lista = _lista_por_destino_nombrado(ficha, destino_raw, titulo_destino)
                if lista is not None:
                    _append_media_unica(lista, media, nombre)
                    continue

            # autor/raiz (o obra sin titulo_destino): intentar match por nombre antes
            # de colgar en la raíz. Si no, la UI manda destino=autor al PDF suelto
            # y el libro nunca se asocia a la obra homónima.
            if destino_raw in ("autor", "raiz") or (
                destino_raw == "obra" and not titulo_destino
            ):
                entidad, _score = _mejor_entidad_por_nombre(ficha, nombre)
                if entidad is not None:
                    _append_media_unica(entidad.multimedia, media, nombre)
                    continue
                if destino_raw in ("autor", "raiz") and ficha.autor is not None:
                    _append_media_unica(ficha.autor.multimedia, media, nombre)
                    continue
                if destino_raw == "raiz" or destino_raw in ("autor", "obra"):
                    if ficha.mitos_leyendas:
                        _append_media_unica(ficha.mitos_leyendas[0].multimedia, media, nombre)
                        continue
                    if ficha.revistas:
                        _append_media_unica(ficha.revistas[0].multimedia, media, nombre)
                        continue
                    if ficha.antologias:
                        _append_media_unica(ficha.antologias[0].multimedia, media, nombre)
                        continue
                # obra sin título y sin match: caer al fallback general
                if destino_raw == "obra":
                    pass
                else:
                    continue

        # Fallback: Dice + raíz
        if ficha.autor is not None:
            if any(m.enlace == enlace or m.enlace == nombre for m in ficha.autor.multimedia):
                continue
            entidad, _score = _mejor_entidad_por_nombre(ficha, nombre)
            if entidad is not None:
                _append_media_unica(entidad.multimedia, media, nombre)
            else:
                _append_media_unica(ficha.autor.multimedia, media, nombre)
            continue

        destino_lista = None
        if ficha.mitos_leyendas:
            destino_lista = ficha.mitos_leyendas[0].multimedia
        elif ficha.revistas:
            destino_lista = ficha.revistas[0].multimedia
        elif ficha.antologias:
            destino_lista = ficha.antologias[0].multimedia
        if destino_lista is not None:
            _append_media_unica(destino_lista, media, nombre)

    return ficha
