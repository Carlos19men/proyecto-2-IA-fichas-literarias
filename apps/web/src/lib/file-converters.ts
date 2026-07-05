/**
 * Funciones para convertir archivos a texto plano en el cliente.
 * Soporta: .txt, .md (directo), .pdf (extracción básica), .docx/.doc (vía backend)
 * Stubs para multimedia: .jpg, .png, .mp3, .mp4
 */

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export type SupportedExtension =
  | ".txt"
  | ".md"
  | ".pdf"
  | ".docx"
  | ".doc"
  | ".jpg"
  | ".png"
  | ".mp3"
  | ".mp4";

const SUPPORTED_EXTENSIONS: SupportedExtension[] = [
  ".txt",
  ".md",
  ".pdf",
  ".docx",
  ".doc",
  ".jpg",
  ".png",
  ".mp3",
  ".mp4",
];

export function getExtension(filename: string): string {
  const idx = filename.lastIndexOf(".");
  return idx >= 0 ? filename.slice(idx).toLowerCase() : "";
}

export function isSupported(filename: string): boolean {
  return SUPPORTED_EXTENSIONS.includes(getExtension(filename) as SupportedExtension);
}

export function getSupportedExtensions(): string[] {
  return [...SUPPORTED_EXTENSIONS];
}

const MEDIA_EXTENSIONS: SupportedExtension[] = [".jpg", ".png", ".mp3", ".mp4"];

/** True si el archivo es multimedia (no debe convertirse a texto ni mandarse al LLM). */
export function isMediaFile(filename: string): boolean {
  return MEDIA_EXTENSIONS.includes(getExtension(filename) as SupportedExtension);
}

export async function fileToText(file: File): Promise<string> {
  const ext = getExtension(file.name) as SupportedExtension;

  switch (ext) {
    case ".txt":
    case ".md":
      return file.text();

    case ".pdf":
      return extractPdfText(file);

    case ".docx":
    case ".doc":
      return extractWordText(file);

    case ".jpg":
    case ".png":
      return `[Imagen: ${file.name} — ${(file.size / 1024).toFixed(1)} KB. Extracción OCR pendiente para PRO-22]`;

    case ".mp3":
      return `[Audio: ${file.name} — ${(file.size / 1024).toFixed(1)} KB. Transcripción pendiente para PRO-22]`;

    case ".mp4":
      return `[Video: ${file.name} — ${(file.size / 1024 / 1024).toFixed(1)} MB. Análisis pendiente para PRO-22]`;

    default:
      throw new Error(`Formato no soportado: ${ext}`);
  }
}

async function extractWordText(file: File): Promise<string> {
  const formData = new FormData();
  formData.append("archivo", file);

  const res = await fetch(`${API_URL}/api/extraer-texto-doc`, {
    method: "POST",
    body: formData,
  });

  if (!res.ok) {
    let detalle = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data?.detail) detalle = String(data.detail);
    } catch {
      // respuesta sin JSON
    }
    throw new Error(detalle);
  }

  const data = await res.json();
  return data.texto ?? "";
}

async function extractPdfText(file: File): Promise<string> {
  const arrayBuffer = await file.arrayBuffer();
  const bytes = new Uint8Array(arrayBuffer);

  const textParts: string[] = [];
  const decoder = new TextDecoder("utf-8", { fatal: false });
  const raw = decoder.decode(bytes);

  const streamMatches = raw.match(/stream\n([\s\S]*?)endstream/g);
  if (streamMatches) {
    for (const match of streamMatches) {
      const content = match.replace(/^stream\n/, "").replace(/endstream$/, "");
      const textMatches = content.match(/\(([^)]*)\)/g);
      if (textMatches) {
        for (const t of textMatches) {
          textParts.push(t.slice(1, -1));
        }
      }
    }
  }

  if (textParts.length > 0) {
    return textParts.join(" ");
  }

  const fallback = raw.replace(/[^\x20-\x7E\xC0-\xFF\n]/g, " ").replace(/\s{3,}/g, "\n");
  const lines = fallback.split("\n").filter((l) => l.trim().length > 20);
  if (lines.length > 0) {
    return lines.join("\n");
  }

  return `[PDF: ${file.name} — No se pudo extraer texto. Se requiere OCR para este archivo]`;
}
