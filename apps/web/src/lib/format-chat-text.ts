/**
 * Normaliza texto del asistente para que listas con • (u otros) se lean bien
 * aunque el LLM las emita en un solo párrafo, y queden listas Markdown válidas.
 */
export function normalizeChatText(text: string): string {
  if (!text) return "";

  let t = text.replace(/\r\n/g, "\n");

  // Viñetas en la misma línea: "texto • A • B" → "texto\n• A\n• B"
  t = t.replace(/([^\n])[ \t]*[•●][ \t]*/g, "$1\n• ");

  // Listas markdown "- item" pegadas en la misma línea
  t = t.replace(
    /([^\n])[ \t]+-[ \t]+(?=["«“A-ZÁÉÍÓÚÜÑ¿¡0-9])/gu,
    "$1\n- ",
  );

  // Numeradas "1. item" en la misma línea
  t = t.replace(/([^\n])[ \t]+(\d{1,2}[.)])[ \t]+/g, "$1\n$2 ");

  // • → "- " para que react-markdown las trate como <ul><li>
  t = t.replace(/^[•●][ \t]+/gm, "- ");
  t = t.replace(/\n[•●][ \t]+/g, "\n- ");

  t = t.replace(/\n{3,}/g, "\n\n");
  return t.trim();
}

/**
 * Enriquecimiento visual: títulos entre comillas → **negrita**
 * si el modelo no trajo Markdown explícito.
 */
export function enrichMarkdownForDisplay(text: string): string {
  let t = normalizeChatText(text);
  if (!t) return t;

  // Evitar doblar si ya viene en **...**
  t = t.replace(
    /(^|[\s(¡¿])[«"“'](?!\*\*)([^«»"“”'\n*]{3,90})[»"”'](?=[\s,.;:)!?…]|$)/gm,
    "$1**$2**",
  );

  return t;
}
