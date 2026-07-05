/**
 * Agrupación de archivos sueltos por la entidad (autor/mito/revista) que
 * probablemente representan, usando comparación difusa de nombres/títulos.
 *
 * Es intencionalmente conservador: ante la duda, dos archivos NO se agrupan.
 * Es más barato que el usuario junte manualmente dos grupos separados a que
 * descubra, después de guardar, que dos autores distintos quedaron mezclados.
 */

/** Umbral de similitud (0-1) a partir del cual dos claves se consideran la misma entidad. */
export const UMBRAL_AGRUPACION = 0.72;

export function normalizarClave(valor: string): string {
  return valor
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function bigramas(texto: string): string[] {
  const compacto = texto.replace(/\s+/g, "");
  const resultado: string[] = [];
  for (let i = 0; i < compacto.length - 1; i++) {
    resultado.push(compacto.slice(i, i + 2));
  }
  return resultado;
}

/** Similitud de Dice sobre bigramas de caracteres. Devuelve un valor entre 0 y 1. */
export function similitud(a: string, b: string): number {
  const na = normalizarClave(a);
  const nb = normalizarClave(b);
  if (!na || !nb) return 0;
  if (na === nb) return 1;

  const ba = bigramas(na);
  const bb = bigramas(nb);
  if (ba.length === 0 || bb.length === 0) return na === nb ? 1 : 0;

  const disponibles = new Map<string, number>();
  for (const bigrama of bb) {
    disponibles.set(bigrama, (disponibles.get(bigrama) ?? 0) + 1);
  }

  let interseccion = 0;
  for (const bigrama of ba) {
    const cantidad = disponibles.get(bigrama) ?? 0;
    if (cantidad > 0) {
      interseccion++;
      disponibles.set(bigrama, cantidad - 1);
    }
  }

  return (2 * interseccion) / (ba.length + bb.length);
}

export interface ItemAgrupable {
  id: string;
  /** Nombre de autor o título detectado; null/vacío nunca se agrupa automáticamente. */
  clave: string | null | undefined;
}

export interface GrupoPropuesto {
  claveRepresentativa: string;
  ids: string[];
}

/**
 * Agrupa items por similitud de su clave usando clustering voraz de enlace simple.
 * Items sin clave (no se pudo detectar autor/título) siempre quedan en su propio grupo.
 */
export function agruparPorClave(
  items: ItemAgrupable[],
  umbral: number = UMBRAL_AGRUPACION,
): GrupoPropuesto[] {
  const grupos: GrupoPropuesto[] = [];

  for (const item of items) {
    const clave = item.clave?.trim();
    if (!clave) {
      grupos.push({ claveRepresentativa: item.id, ids: [item.id] });
      continue;
    }

    const existente = grupos.find(
      (g) => g.claveRepresentativa && similitud(g.claveRepresentativa, clave) >= umbral,
    );

    if (existente) {
      existente.ids.push(item.id);
    } else {
      grupos.push({ claveRepresentativa: clave, ids: [item.id] });
    }
  }

  return grupos;
}
