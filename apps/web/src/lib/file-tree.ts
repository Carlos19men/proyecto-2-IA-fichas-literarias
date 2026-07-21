/**
 * Utilidades para recorrer archivos y carpetas soltados en el dropzone
 * (drag & drop de carpetas vía la API de entradas del sistema de archivos)
 * o seleccionados con <input webkitdirectory>.
 */

export interface ArchivoConRuta {
  file: File;
  /** Ruta relativa dentro de la carpeta soltada, ej. "Andres_Blanco/bio.docx". Sin carpeta = solo el nombre. */
  rutaRelativa: string;
}

interface FileSystemEntryLike {
  isFile: boolean;
  isDirectory: boolean;
  name: string;
  file(successCallback: (file: File) => void, errorCallback?: (err: unknown) => void): void;
  createReader(): FileSystemDirectoryReaderLike;
}

interface FileSystemDirectoryReaderLike {
  readEntries(
    successCallback: (entries: FileSystemEntryLike[]) => void,
    errorCallback?: (err: unknown) => void,
  ): void;
}

function leerEntradasDirectorio(reader: FileSystemDirectoryReaderLike): Promise<FileSystemEntryLike[]> {
  return new Promise((resolve, reject) => {
    const acumulado: FileSystemEntryLike[] = [];
    const leerLote = () => {
      reader.readEntries((entradas) => {
        if (entradas.length === 0) {
          resolve(acumulado);
        } else {
          acumulado.push(...entradas);
          leerLote();
        }
      }, reject);
    };
    leerLote();
  });
}

async function recorrerEntrada(entry: FileSystemEntryLike, rutaBase: string): Promise<ArchivoConRuta[]> {
  if (entry.isFile) {
    return new Promise((resolve, reject) => {
      entry.file((file) => {
        resolve([{ file, rutaRelativa: rutaBase ? `${rutaBase}/${file.name}` : file.name }]);
      }, reject);
    });
  }

  if (entry.isDirectory) {
    const reader = entry.createReader();
    const entradas = await leerEntradasDirectorio(reader);
    const nuevaRuta = rutaBase ? `${rutaBase}/${entry.name}` : entry.name;
    const listas = await Promise.all(entradas.map((hijo) => recorrerEntrada(hijo, nuevaRuta)));
    return listas.flat();
  }

  return [];
}

/** Expande un DataTransferItemList (drag & drop), incluyendo carpetas anidadas. */
export async function expandirDataTransferItems(items: DataTransferItemList): Promise<ArchivoConRuta[]> {
  const tareas: Promise<ArchivoConRuta[]>[] = [];

  for (let i = 0; i < items.length; i++) {
    const item = items[i];
    const asEntry = (item as unknown as { webkitGetAsEntry?: () => FileSystemEntryLike | null }).webkitGetAsEntry;
    const entry = asEntry ? asEntry.call(item) : null;

    if (entry) {
      tareas.push(recorrerEntrada(entry, ""));
    } else {
      const file = item.getAsFile();
      if (file) tareas.push(Promise.resolve([{ file, rutaRelativa: file.name }]));
    }
  }

  const resultados = await Promise.all(tareas);
  return resultados.flat();
}

/** Convierte un FileList (input normal o `webkitdirectory`) preservando la ruta de carpeta si existe. */
export function archivosDesdeInput(fileList: FileList): ArchivoConRuta[] {
  return Array.from(fileList).map((file) => ({
    file,
    rutaRelativa: (file as unknown as { webkitRelativePath?: string }).webkitRelativePath || file.name,
  }));
}

/** Segmentos no vacíos de una ruta relativa (`Autor/Libro/a.jpg` → `["Autor","Libro","a.jpg"]`). */
export function segmentosDeRuta(rutaRelativa: string): string[] {
  return rutaRelativa.split(/[/\\]/).filter(Boolean);
}

/** Nombre de la carpeta contenedora de un archivo, o null si el archivo vino suelto. */
export function carpetaDe(rutaRelativa: string): string | null {
  const partes = segmentosDeRuta(rutaRelativa);
  return partes.length > 1 ? partes[0] : null;
}

/**
 * Segundo segmento de carpeta (hijo bajo la raíz del grupo).
 * `Autor/Los_piratas/portada.jpg` → `"Los_piratas"`; `Autor/bio.docx` → null.
 */
export function hijoDeRuta(rutaRelativa: string): string | null {
  const partes = segmentosDeRuta(rutaRelativa);
  return partes.length >= 3 ? partes[1] : null;
}
