/**
 * Resuelve URLs relativas del backend (p. ej. /api/multimedia/.../archivo)
 * frente a la base de la API. Las URLs absolutas http(s) se dejan igual.
 */
export function resolveApiUrl(
  url: string,
  base: string = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000",
): string {
  if (!url) return url;
  if (/^https?:\/\//i.test(url)) return url;
  const root = base.replace(/\/$/, "");
  return `${root}${url.startsWith("/") ? url : `/${url}`}`;
}
