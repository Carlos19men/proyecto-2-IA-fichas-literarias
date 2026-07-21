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
  destino?: DestinoMultimediaApi;
  titulo_destino?: string;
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
