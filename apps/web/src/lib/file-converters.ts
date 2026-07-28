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
  | ".jpeg"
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
  ".jpeg",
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

const MEDIA_EXTENSIONS: SupportedExtension[] = [".jpg", ".jpeg", ".png", ".mp3", ".mp4"];
const IMAGE_EXTENSIONS: SupportedExtension[] = [".jpg", ".jpeg", ".png"];

/** True si el archivo es multimedia (no debe convertirse a texto ni mandarse al LLM). */
export function isMediaFile(filename: string): boolean {
  return MEDIA_EXTENSIONS.includes(getExtension(filename) as SupportedExtension);
}

/** True si es imagen durable (JPG/JPEG/PNG) que debe subirse a /api/multimedia/imagenes. */
export function isImageFile(filename: string): boolean {
  return IMAGE_EXTENSIONS.includes(getExtension(filename) as SupportedExtension);
}

export async function fileToText(file: File): Promise<string> {
  const ext = getExtension(file.name) as SupportedExtension;

  switch (ext) {
    case ".txt":
    case ".md":
      return file.text();

    case ".pdf":
    case ".docx":
    case ".doc":
      return extractTextViaBackend(file);

    case ".jpg":
    case ".jpeg":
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

/**
 * Convierte .docx/.doc/.pdf a texto usando el backend, que tiene extractores
 * de calidad (mammoth para Word, PyMuPDF para PDF) y detecta cuando un PDF no
 * tiene capa de texto (escaneado) para devolver un mensaje claro.
 */
async function extractTextViaBackend(file: File): Promise<string> {
  const formData = new FormData();
  formData.append("archivo", file);

  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/extraer-texto-doc`, {
      method: "POST",
      body: formData,
    });
  } catch {
    throw new Error(
      "No se pudo conectar con el backend para leer el archivo. Verifica que el servidor esté encendido."
    );
  }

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
