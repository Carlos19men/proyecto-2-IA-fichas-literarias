/**
 * Modelo y helpers de agrupación jerárquica Autor/raíz → hijo (obra) → multimedia.
 */

export type DestinoMultimediaApi =
  | "autor"
  | "obra"
  | "mito"
  | "revista"
  | "antologia"
  | "raiz";

export type TipoSlotHijo = "obra";

export interface SlotHijo {
  id: string;
  tipo: TipoSlotHijo;
  titulo: string;
  multimediaIds: string[];
}

export interface MultimediaPayloadItem {
  nombre: string;
  tipo?: string;
  doc_id?: string;
  media_id?: string;
  mime_type?: string;
  width?: number;
  height?: number;
  enlace?: string;
  destino?: DestinoMultimediaApi;
  titulo_destino?: string;
}

/** Construye el item de multimedia para generar-ficha-grupo. */
export function payloadDesdeArchivoMedia(opts: {
  nombre: string;
  destino?: DestinoMultimediaApi;
  titulo_destino?: string;
  docId?: string;
  mediaId?: string;
  mimeType?: string;
  width?: number;
  height?: number;
  enlace?: string;
  tipo?: string;
}): MultimediaPayloadItem {
  const item: MultimediaPayloadItem = { nombre: opts.nombre };
  if (opts.tipo) item.tipo = opts.tipo;
  if (opts.destino) item.destino = opts.destino;
  if (opts.titulo_destino) item.titulo_destino = opts.titulo_destino;
  if (opts.docId) item.doc_id = opts.docId;
  if (opts.mediaId) {
    item.media_id = opts.mediaId;
    item.tipo = opts.tipo || "imagen";
    if (opts.mimeType) item.mime_type = opts.mimeType;
    if (opts.width != null) item.width = opts.width;
    if (opts.height != null) item.height = opts.height;
    if (opts.enlace) item.enlace = opts.enlace;
  }
  return item;
}

/** Destinos de API válidos en v1 (crítica/agrupación quedan fuera del schema). */
export const DESTINOS_V1: ReadonlySet<string> = new Set([
  "autor",
  "obra",
  "mito",
  "revista",
  "antologia",
  "raiz",
]);

/**
 * Mapea el tipo detectado del grupo a un destino de raíz para la API.
 * Desconocido → autor (comportamiento histórico del adjuntar).
 */
export function destinoRaizDesdeTipo(
  tipoDetectado?: string | null,
): Exclude<DestinoMultimediaApi, "obra"> {
  switch (tipoDetectado) {
    case "mito":
      return "mito";
    case "revista":
      return "revista";
    case "autor":
      return "autor";
    default:
      return "autor";
  }
}

export function tituloHijoLegible(raw: string): string {
  return raw.replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim() || raw;
}

export function grupoTieneContenido(grupo: {
  archivoIds: string[];
  multimediaIds: string[];
  hijos: SlotHijo[];
}): boolean {
  return (
    grupo.archivoIds.length > 0 ||
    grupo.multimediaIds.length > 0 ||
    grupo.hijos.some((h) => h.multimediaIds.length > 0)
  );
}

/** Quita un id de multimedia de la raíz y de todos los slots hijos. */
export function quitarMediaDeGrupo<T extends { multimediaIds: string[]; hijos: SlotHijo[] }>(
  grupo: T,
  archivoId: string,
): T {
  return {
    ...grupo,
    multimediaIds: grupo.multimediaIds.filter((id) => id !== archivoId),
    hijos: grupo.hijos.map((h) => ({
      ...h,
      multimediaIds: h.multimediaIds.filter((id) => id !== archivoId),
    })),
  };
}
