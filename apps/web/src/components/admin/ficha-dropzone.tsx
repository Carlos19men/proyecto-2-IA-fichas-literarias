"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getSupportedExtensions, isImageFile, isMediaFile, isSupported } from "@/lib/file-converters";
import {
  archivosDesdeInput,
  carpetaDe,
  expandirDataTransferItems,
  hijoDeRuta,
  type ArchivoConRuta,
} from "@/lib/file-tree";
import { agruparPorClave, type ItemAgrupable } from "@/lib/entity-grouping";
import {
  destinoRaizDesdeTipo,
  grupoTieneContenido,
  payloadDesdeArchivoMedia,
  quitarMediaDeGrupo,
  tituloHijoLegible,
  type MultimediaPayloadItem,
  type SlotHijo,
} from "@/lib/hierarchical-grouping";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useToast } from "@/hooks/use-toast";
import {
  Loader2,
  Upload,
  FileText,
  X,
  Copy,
  Save,
  RotateCcw,
  FolderOpen,
  FolderInput,
  CheckCircle2,
  Image as ImageIcon,
  Music,
  Video,
  AlertTriangle,
  ArrowLeft,
  Plus,
  BookOpen,
} from "lucide-react";

const MODELOS = [
  { id: "llama3", label: "Llama 3 (8B)" },
  { id: "llama3:70b", label: "Llama 3 (70B)" },
  { id: "qwen2.5:7b", label: "Qwen 2.5 (7B)" },
  { id: "qwen2.5:3b", label: "Qwen 2.5 (3B)" },
];

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const NUEVO_GRUPO = "__nuevo_grupo__";
/** Mover multimedia a la raíz del grupo (autor/mito/revista). */
const DESTINO_RAIZ = "__raiz__";
/** Crear un slot de obra nuevo al asignar multimedia. */
const NUEVA_OBRA = "__nueva_obra__";

type TipoContenido = "texto" | "multimedia";

/** Respuesta por archivo del endpoint /api/preparar-lote */
interface BackendArchivoMetadata {
  archivo_id: string | null;
  doc_id?: string | null;
  job_id?: string | null;
  nombre: string;
  tipo_detectado: string;
  clave_entidad: string | null;
  n_caracteres: number;
  n_chunks: number;
  total_paginas?: number | null;
  pages_ocr?: number;
  progress_pct?: number;
  estado: "listo" | "demasiado_largo" | "escaneado" | "indexando" | "indexado" | "error";
  sugerencia: string | null;
  deduplicated?: boolean;
}

interface JobStatusPayload {
  job_id: string;
  doc_id: string;
  status: string;
  checkpoint_page: number;
  total_paginas: number | null;
  pages_done: number;
  pages_ocr: number;
  pages_text_layer: number;
  pages_error: number;
  n_chunks: number;
  progress_pct: number;
  error?: string | null;
}

interface ArchivoProcesado {
  id: string;
  file: File;
  rutaRelativa: string;
  carpeta: string | null;
  /** Segundo segmento de carpeta (obra), si la ruta es Raiz/Hijo/archivo. */
  hijoCarpeta: string | null;
  tipo: TipoContenido;
  status: "procesando" | "listo" | "error" | "indexando";
  error?: string;
  /** ID en el LoteStore del backend (solo archivos de texto procesados por el backend). */
  archivoId?: string;
  /** DocumentoPDF canónico (ingesta V2). */
  docId?: string;
  jobId?: string;
  progressPct?: number;
  totalPaginas?: number | null;
  pagesOcr?: number;
  nChunks?: number;
  /** Imagen durable (GridFS). */
  mediaId?: string;
  mimeType?: string;
  width?: number;
  height?: number;
  enlace?: string;
  sizeBytes?: number;
  deduplicated?: boolean;
  tipoDetectado?: "autor" | "mito" | "revista" | "desconocido";
  claveEntidad?: string | null;
  /** Aviso ámbar para archivos demasiado largos, OCR o indexación asíncrona. */
  sugerencia?: string;
}

interface BackendImagenUpload {
  media_id: string;
  nombre: string;
  mime_type: string;
  width: number | null;
  height: number | null;
  size_bytes: number;
  enlace: string;
  deduplicated?: boolean;
}

interface Grupo {
  id: string;
  nombre: string;
  origen: "carpeta" | "propuesto" | "manual";
  archivoIds: string[];
  /** Multimedia de la entidad raíz (autor / mito / revista). */
  multimediaIds: string[];
  /** Slots hijos (v1: obras) con su propia multimedia. */
  hijos: SlotHijo[];
}

function grupoVacio(): Pick<Grupo, "multimediaIds" | "hijos"> {
  return { multimediaIds: [], hijos: [] };
}

/** Clona hijos y asegura un slot de obra por título. Devuelve el índice del slot. */
function asegurarSlotObra(hijos: SlotHijo[], tituloRaw: string): { hijos: SlotHijo[]; index: number } {
  const titulo = tituloHijoLegible(tituloRaw);
  const cloned = hijos.map((h) => ({ ...h, multimediaIds: [...h.multimediaIds] }));
  const index = cloned.findIndex(
    (h) => h.titulo.toLowerCase() === titulo.toLowerCase() || h.titulo.toLowerCase() === tituloRaw.toLowerCase(),
  );
  if (index >= 0) return { hijos: cloned, index };
  cloned.push({
    id: generarId("obra"),
    tipo: "obra",
    titulo,
    multimediaIds: [],
  });
  return { hijos: cloned, index: cloned.length - 1 };
}

interface Conflicto {
  campo: string;
  valores: { valor: string; origen: string }[];
}

interface ResultadoFicha {
  grupoNombre: string;
  ficha: Record<string, unknown>;
  conflictos: Conflicto[];
  archivosFallidos: { archivo: string; error: string }[];
  guardando: boolean;
  guardado: boolean;
}

let contadorId = 0;
function generarId(prefijo: string): string {
  contadorId += 1;
  return `${prefijo}-${Date.now()}-${contadorId}`;
}

const TIPO_LABELS: Record<string, string> = {
  autor: "Autor",
  mito: "Mito",
  revista: "Revista",
  desconocido: "Desconocido",
};

/** Devuelve el tipo predominante (sin contar "desconocido") entre los archivos de texto de un grupo. */
function tipoPredominanteGrupo(archivoIds: string[], archivoPorId: Map<string, ArchivoProcesado>): string | undefined {
  const tipos = archivoIds
    .map((id) => archivoPorId.get(id)?.tipoDetectado)
    .filter((t): t is NonNullable<ArchivoProcesado["tipoDetectado"]> => Boolean(t) && t !== "desconocido");
  if (tipos.length === 0) return undefined;
  const counts = tipos.reduce<Record<string, number>>(
    (acc, t) => ({ ...acc, [t]: (acc[t] || 0) + 1 }),
    {}
  );
  return Object.entries(counts).sort((a, b) => b[1] - a[1])[0]?.[0];
}

function iconoMultimedia(nombre: string) {
  const ext = nombre.toLowerCase().split(".").pop() || "";
  if (ext === "jpg" || ext === "jpeg" || ext === "png") return <ImageIcon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />;
  if (ext === "mp3") return <Music className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />;
  return <Video className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />;
}

export function FichaDropzone() {
  const { toast } = useToast();

  const [fase, setFase] = useState<"carga" | "revision" | "resultados">("carga");
  const [nombreAutor, setNombreAutor] = useState("");
  const [modelo, setModelo] = useState(MODELOS[0].id);
  const [dragOver, setDragOver] = useState(false);

  const [archivos, setArchivos] = useState<ArchivoProcesado[]>([]);
  const [grupos, setGrupos] = useState<Grupo[]>([]);
  const [sinAsignarMultimedia, setSinAsignarMultimedia] = useState<string[]>([]);

  const [analizando, setAnalizando] = useState(false);
  const [generando, setGenerando] = useState(false);
  const [resultados, setResultados] = useState<ResultadoFicha[]>([]);

  const inputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);

  const archivoPorId = useMemo(() => new Map(archivos.map((a) => [a.id, a])), [archivos]);

  // ─── Fase 1: carga de archivos/carpetas ────────────────────────────

  const procesarEntradas = useCallback(async (entradas: ArchivoConRuta[]) => {
    const validas = entradas.filter((e) => isSupported(e.file.name));
    if (validas.length === 0) return;

    const nuevos: ArchivoProcesado[] = validas.map(({ file, rutaRelativa }) => {
      const esMedia = isMediaFile(file.name);
      const esImagen = isImageFile(file.name);
      return {
        id: generarId("arch"),
        file,
        rutaRelativa,
        carpeta: carpetaDe(rutaRelativa),
        hijoCarpeta: hijoDeRuta(rutaRelativa),
        tipo: esMedia ? "multimedia" : "texto",
        // Imágenes: procesando hasta subir a GridFS. Audio/video: listos (legacy). Texto: preparar-lote.
        status: esImagen ? "procesando" : esMedia ? "listo" : "procesando",
      };
    });

    setArchivos((prev) => [...prev, ...nuevos]);

    const imagenesNuevas = nuevos.filter((n) => isImageFile(n.file.name));
    const textoNuevos = nuevos.filter((n) => n.tipo === "texto");

    // Subir imágenes en paralelo (independiente del lote de texto).
    if (imagenesNuevas.length > 0) {
      await Promise.all(
        imagenesNuevas.map(async (entrada) => {
          try {
            const formData = new FormData();
            formData.append("archivo", entrada.file);
            const res = await fetch(`${API_URL}/api/multimedia/imagenes`, {
              method: "POST",
              body: formData,
            });
            if (!res.ok) {
              let detalle = `HTTP ${res.status}`;
              const errText = await res.text().catch(() => "");
              if (errText) {
                try {
                  const errJson = JSON.parse(errText);
                  if (errJson?.detail) detalle = String(errJson.detail);
                  else detalle = errText.slice(0, 200);
                } catch {
                  detalle = errText.slice(0, 200);
                }
              }
              setArchivos((prev) =>
                prev.map((a) =>
                  a.id === entrada.id
                    ? { ...a, status: "error" as const, error: detalle }
                    : a
                )
              );
              return;
            }
            const data: BackendImagenUpload = await res.json();
            setArchivos((prev) => {
              // Ignorar respuesta si el usuario ya eliminó el archivo.
              if (!prev.some((a) => a.id === entrada.id)) return prev;
              return prev.map((a) =>
                a.id === entrada.id
                  ? {
                      ...a,
                      status: "listo" as const,
                      mediaId: data.media_id,
                      mimeType: data.mime_type,
                      width: data.width ?? undefined,
                      height: data.height ?? undefined,
                      enlace: data.enlace,
                      sizeBytes: data.size_bytes,
                      deduplicated: data.deduplicated,
                      error: undefined,
                    }
                  : a
              );
            });
          } catch {
            setArchivos((prev) =>
              prev.map((a) =>
                a.id === entrada.id
                  ? {
                      ...a,
                      status: "error" as const,
                      error:
                        "No se pudo conectar con el backend para subir la imagen. Verifica que el servidor esté encendido.",
                    }
                  : a
              )
            );
          }
        })
      );
    }

    if (textoNuevos.length === 0) return;

    // Single batch request: extract + chunk + detect type — text never leaves backend.
    try {
      const formData = new FormData();
      textoNuevos.forEach((entrada) => formData.append("archivos", entrada.file));

      const res = await fetch(`${API_URL}/api/preparar-lote`, {
        method: "POST",
        body: formData,
      });

      if (!res.ok) {
        const errText = await res.text().catch(() => `HTTP ${res.status}`);
        setArchivos((prev) =>
          prev.map((a) =>
            textoNuevos.some((n) => n.id === a.id)
              ? { ...a, status: "error" as const, error: `Error del servidor: ${errText.slice(0, 150)}` }
              : a
          )
        );
        return;
      }

      const data = await res.json();
      const resultados: BackendArchivoMetadata[] = data.archivos;

      setArchivos((prev) => {
        // Results are returned in the same order files were appended to FormData.
        const idxMap = new Map(textoNuevos.map((n, i) => [n.id, i]));
        return prev.map((a) => {
          const idx = idxMap.get(a.id);
          if (idx === undefined) return a;
          const r = resultados[idx];
          if (!r) return { ...a, status: "error" as const, error: "Sin respuesta del servidor para este archivo." };

          if (r.estado === "error") {
            return { ...a, status: "error" as const, error: r.sugerencia || "Error al procesar el archivo." };
          }
          if (r.estado === "indexando" || r.estado === "indexado") {
            // PDF V2 durable: multimedia documental con job asíncrono.
            return {
              ...a,
              tipo: "multimedia" as TipoContenido,
              status: (r.estado === "indexado" ? "listo" : "indexando") as ArchivoProcesado["status"],
              docId: r.doc_id ?? undefined,
              jobId: r.job_id ?? undefined,
              progressPct: r.progress_pct ?? (r.estado === "indexado" ? 100 : 0),
              totalPaginas: r.total_paginas ?? null,
              pagesOcr: r.pages_ocr ?? 0,
              nChunks: r.n_chunks ?? 0,
              tipoDetectado: r.tipo_detectado as ArchivoProcesado["tipoDetectado"],
              claveEntidad: r.clave_entidad,
              sugerencia: r.sugerencia ?? undefined,
            };
          }
          if (r.estado === "escaneado") {
            // PDFs escaneados (legado): no hay texto indexable, quedan como multimedia.
            return {
              ...a,
              tipo: "multimedia" as TipoContenido,
              status: "listo" as const,
              archivoId: r.archivo_id ?? undefined,
              tipoDetectado: r.tipo_detectado as ArchivoProcesado["tipoDetectado"],
              claveEntidad: r.clave_entidad,
              sugerencia: r.sugerencia ?? undefined,
            };
          }
          if (r.estado === "demasiado_largo") {
            // PDFs largos con capa de texto (legado): siguen siendo archivos textuales para
            // enviar su archivoId al backend, pero muestran aviso ámbar porque su
            // contenido no se usará completo para ficha sino para búsqueda.
            return {
              ...a,
              status: "listo" as const,
              archivoId: r.archivo_id ?? undefined,
              tipoDetectado: r.tipo_detectado as ArchivoProcesado["tipoDetectado"],
              claveEntidad: r.clave_entidad,
              sugerencia: r.sugerencia ?? undefined,
            };
          }
          return {
            ...a,
            status: "listo" as const,
            archivoId: r.archivo_id ?? undefined,
            tipoDetectado: r.tipo_detectado as ArchivoProcesado["tipoDetectado"],
            claveEntidad: r.clave_entidad,
          };
        });
      });
    } catch (err) {
      setArchivos((prev) =>
        prev.map((a) =>
          textoNuevos.some((n) => n.id === a.id)
            ? {
                ...a,
                status: "error" as const,
                error: "No se pudo conectar con el backend. Verifica que el servidor esté encendido.",
              }
            : a
        )
      );
    }
  }, []);

  // Polling de jobs PDF V2 con backoff; se cancela al desmontar.
  const pendingJobKey = archivos
    .filter((a) => a.status === "indexando" && a.jobId)
    .map((a) => `${a.id}:${a.jobId}`)
    .sort()
    .join("|");

  useEffect(() => {
    if (!pendingJobKey) return;

    let cancelled = false;
    let delay = 1500;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const poll = async () => {
      if (cancelled) return;
      const snapshot = pendingJobKey.split("|").map((pair) => {
        const [id, jobId] = pair.split(":");
        return { id, jobId };
      });
      let stillPending = false;
      for (const arch of snapshot) {
        if (!arch.jobId) continue;
        try {
          const res = await fetch(`${API_URL}/api/ingestas/${arch.jobId}`);
          if (!res.ok) {
            stillPending = true;
            continue;
          }
          const job: JobStatusPayload = await res.json();
          const done = job.status === "completed";
          const failed = job.status === "failed";
          setArchivos((prev) =>
            prev.map((a) =>
              a.id !== arch.id
                ? a
                : {
                    ...a,
                    status: done ? "listo" : failed ? "error" : "indexando",
                    progressPct: job.progress_pct,
                    totalPaginas: job.total_paginas,
                    pagesOcr: job.pages_ocr,
                    nChunks: job.n_chunks,
                    error: failed ? job.error || "Ingesta PDF fallida" : undefined,
                    sugerencia: done
                      ? `Indexado: ${job.total_paginas ?? "?"} págs, ${job.pages_ocr} OCR, ${job.n_chunks} chunks`
                      : failed
                        ? job.error || "Fallo recuperable — puedes reintentar"
                        : `Ingesta PDF: ${job.status} · pág ${job.pages_done}/${job.total_paginas ?? "?"} · ${job.progress_pct}%`,
                  }
            )
          );
          if (!done && !failed) stillPending = true;
        } catch {
          stillPending = true;
        }
      }
      if (!cancelled && stillPending) {
        delay = Math.min(delay * 1.4, 8000);
        timer = setTimeout(poll, delay);
      }
    };

    timer = setTimeout(poll, delay);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [pendingJobKey]);

  const reintentarPdf = async (archivoId: string) => {
    const arch = archivoPorId.get(archivoId);
    if (!arch?.jobId) return;
    try {
      const res = await fetch(`${API_URL}/api/ingestas/${arch.jobId}/reintentar`, { method: "POST" });
      if (!res.ok) {
        const err = await res.text();
        toast({ variant: "destructive", title: "No se pudo reintentar", description: err.slice(0, 200) });
        return;
      }
      const data = await res.json();
      setArchivos((prev) =>
        prev.map((a) =>
          a.id === archivoId
            ? {
                ...a,
                status: "indexando",
                jobId: data.job_id,
                docId: data.doc_id,
                error: undefined,
                progressPct: 0,
                sugerencia: "Reencolado — esperando al worker…",
              }
            : a
        )
      );
    } catch (err) {
      toast({ variant: "destructive", title: "Error de red al reintentar", description: String(err) });
    }
  };

  const reintentarImagen = async (archivoId: string) => {
    const arch = archivoPorId.get(archivoId);
    if (!arch || !isImageFile(arch.file.name)) return;
    setArchivos((prev) =>
      prev.map((a) =>
        a.id === archivoId
          ? { ...a, status: "procesando", error: undefined, mediaId: undefined, enlace: undefined }
          : a
      )
    );
    try {
      const formData = new FormData();
      formData.append("archivo", arch.file);
      const res = await fetch(`${API_URL}/api/multimedia/imagenes`, {
        method: "POST",
        body: formData,
      });
      if (!res.ok) {
        let detalle = `HTTP ${res.status}`;
        const errText = await res.text().catch(() => "");
        if (errText) {
          try {
            const errJson = JSON.parse(errText);
            if (errJson?.detail) detalle = String(errJson.detail);
            else detalle = errText.slice(0, 200);
          } catch {
            detalle = errText.slice(0, 200);
          }
        }
        setArchivos((prev) =>
          prev.map((a) =>
            a.id === archivoId ? { ...a, status: "error" as const, error: detalle } : a
          )
        );
        return;
      }
      const data: BackendImagenUpload = await res.json();
      setArchivos((prev) => {
        if (!prev.some((a) => a.id === archivoId)) return prev;
        return prev.map((a) =>
          a.id === archivoId
            ? {
                ...a,
                status: "listo" as const,
                mediaId: data.media_id,
                mimeType: data.mime_type,
                width: data.width ?? undefined,
                height: data.height ?? undefined,
                enlace: data.enlace,
                sizeBytes: data.size_bytes,
                deduplicated: data.deduplicated,
                error: undefined,
              }
            : a
        );
      });
    } catch (err) {
      setArchivos((prev) =>
        prev.map((a) =>
          a.id === archivoId
            ? {
                ...a,
                status: "error" as const,
                error: "No se pudo conectar con el backend para subir la imagen.",
              }
            : a
        )
      );
      toast({ variant: "destructive", title: "Error de red al reintentar imagen", description: String(err) });
    }
  };

  const handleDrop = useCallback(
    async (e: React.DragEvent) => {
      e.preventDefault();
      setDragOver(false);
      if (e.dataTransfer.items && e.dataTransfer.items.length > 0) {
        const entradas = await expandirDataTransferItems(e.dataTransfer.items);
        procesarEntradas(entradas);
      } else {
        procesarEntradas(Array.from(e.dataTransfer.files).map((file) => ({ file, rutaRelativa: file.name })));
      }
    },
    [procesarEntradas]
  );

  const handleFileInput = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      if (e.target.files) procesarEntradas(archivosDesdeInput(e.target.files));
      e.target.value = "";
    },
    [procesarEntradas]
  );

  const removeArchivo = (id: string) => {
    setArchivos((prev) => prev.filter((a) => a.id !== id));
  };

  const archivosListos = archivos.filter((a) => a.status === "listo");
  const archivosTextoListos = archivosListos.filter((a) => a.tipo === "texto");
  const hayArchivosProcesando = archivos.some((a) => a.status === "procesando" || a.status === "indexando");
  const pdfsPendientes = archivos.filter((a) => a.status === "indexando");
  const pdfsFallidos = archivos.filter((a) => a.status === "error" && a.docId);
  const imagenesFallidas = archivos.filter(
    (a) => a.status === "error" && isImageFile(a.file.name) && !a.docId
  );
  const imagenesPendientes = archivos.filter(
    (a) => a.status === "procesando" && isImageFile(a.file.name)
  );

  // ─── Transición carga -> revisión: agrupar por carpeta y por entidad detectada ──

  const handleAnalizarAgrupacion = async () => {
    setAnalizando(true);

    const textoListos = archivosListos.filter((a) => a.tipo === "texto");
    const mediaListos = archivosListos.filter((a) => a.tipo === "multimedia");

    const nuevosGrupos: Grupo[] = [];

    // 1. Grupo por subcarpeta (determinístico, gana siempre).
    const porCarpeta = new Map<string, ArchivoProcesado[]>();
    const textoSueltos: ArchivoProcesado[] = [];
    for (const archivo of textoListos) {
      if (archivo.carpeta) {
        const lista = porCarpeta.get(archivo.carpeta) || [];
        lista.push(archivo);
        porCarpeta.set(archivo.carpeta, lista);
      } else {
        textoSueltos.push(archivo);
      }
    }
    for (const [carpeta, lista] of porCarpeta) {
      nuevosGrupos.push({
        id: generarId("grupo"),
        nombre: carpeta,
        origen: "carpeta",
        archivoIds: lista.map((a) => a.id),
        ...grupoVacio(),
      });
    }

    // 2. Archivos sueltos.
    //    - Un solo archivo suelto: NO se analiza como agrupación (se trata como
    //      su propia ficha directamente). Así un upload individual no pasa por la
    //      detección de entidad ni se comporta "como una carpeta".
    //    - Dos o más: se detecta la entidad (autor/mito/revista) y se agrupan por
    //      similitud, para proponer juntar los que probablemente son la misma ficha.
    if (textoSueltos.length === 1) {
      const unico = textoSueltos[0];
      nuevosGrupos.push({
        id: generarId("grupo"),
        nombre: unico.file.name,
        origen: "manual",
        archivoIds: [unico.id],
        ...grupoVacio(),
      });
    } else if (textoSueltos.length >= 2) {
      // Use metadata already stored by /api/preparar-lote (no extra API call needed).
      const items: ItemAgrupable[] = textoSueltos.map((archivo) => ({
        id: archivo.id,
        clave: archivo.claveEntidad ?? null,
      }));

      const clusters = agruparPorClave(items);
      for (const cluster of clusters) {
        const archivosCluster = cluster.ids
          .map((id) => textoSueltos.find((a) => a.id === id))
          .filter((a): a is ArchivoProcesado => Boolean(a));
        if (archivosCluster.length === 0) continue;
        nuevosGrupos.push({
          id: generarId("grupo"),
          nombre: cluster.claveRepresentativa.startsWith("arch-")
            ? archivosCluster[0].file.name
            : cluster.claveRepresentativa,
          origen: archivosCluster.length > 1 ? "propuesto" : "manual",
          archivoIds: archivosCluster.map((a) => a.id),
          ...grupoVacio(),
        });
      }
    }

    // 3. Multimedia: carpeta → grupo; subcarpeta → slot obra; suelta → un solo grupo o sin asignar.
    const sinAsignar: string[] = [];
    for (const media of mediaListos) {
      let grupoDestino: Grupo | undefined;
      if (media.carpeta) {
        grupoDestino = nuevosGrupos.find((g) => g.origen === "carpeta" && g.nombre === media.carpeta);
      }
      if (!grupoDestino && nuevosGrupos.length === 1) {
        grupoDestino = nuevosGrupos[0];
      }
      if (!grupoDestino) {
        sinAsignar.push(media.id);
        continue;
      }
      if (media.hijoCarpeta) {
        const { hijos, index } = asegurarSlotObra(grupoDestino.hijos, media.hijoCarpeta);
        hijos[index].multimediaIds.push(media.id);
        grupoDestino.hijos = hijos;
      } else {
        grupoDestino.multimediaIds.push(media.id);
      }
    }

    setGrupos(nuevosGrupos);
    setSinAsignarMultimedia(sinAsignar);
    setAnalizando(false);
    setFase("revision");
  };

  // ─── Fase 2: revisión y reorganización manual de grupos ────────────

  const moverArchivo = (archivoId: string, esMultimedia: boolean, destino: string) => {
    setGrupos((prev) => {
      let sinOrigen = prev.map((g) => {
        if (!esMultimedia) {
          return { ...g, archivoIds: g.archivoIds.filter((id) => id !== archivoId) };
        }
        return quitarMediaDeGrupo(g, archivoId);
      });
      sinOrigen = sinOrigen.filter(grupoTieneContenido);

      if (destino === NUEVO_GRUPO) {
        const archivo = archivoPorId.get(archivoId);
        sinOrigen.push({
          id: generarId("grupo"),
          nombre: archivo?.file.name || "Nuevo grupo",
          origen: "manual",
          archivoIds: esMultimedia ? [] : [archivoId],
          multimediaIds: esMultimedia ? [archivoId] : [],
          hijos: [],
        });
        return sinOrigen;
      }

      return sinOrigen.map((g) =>
        g.id === destino
          ? {
              ...g,
              archivoIds: esMultimedia ? g.archivoIds : [...g.archivoIds, archivoId],
              multimediaIds: esMultimedia ? [...g.multimediaIds, archivoId] : g.multimediaIds,
            }
          : g
      );
    });

    if (esMultimedia) {
      setSinAsignarMultimedia((prev) => prev.filter((id) => id !== archivoId));
    }
  };

  /** Reasigna multimedia dentro del mismo grupo: raíz, obra existente o nueva obra. */
  const moverMediaEnGrupo = (grupoId: string, archivoId: string, destinoSlot: string) => {
    setGrupos((prev) =>
      prev.map((g) => {
        if (g.id !== grupoId) return g;
        const limpio = quitarMediaDeGrupo(g, archivoId);
        if (destinoSlot === DESTINO_RAIZ) {
          return { ...limpio, multimediaIds: [...limpio.multimediaIds, archivoId] };
        }
        if (destinoSlot === NUEVA_OBRA) {
          const archivo = archivoPorId.get(archivoId);
          const tituloBase = archivo?.hijoCarpeta || archivo?.file.name.replace(/\.[^.]+$/, "") || "Nueva obra";
          const { hijos, index } = asegurarSlotObra(limpio.hijos, tituloBase);
          if (!hijos[index].multimediaIds.includes(archivoId)) {
            hijos[index].multimediaIds.push(archivoId);
          }
          return { ...limpio, hijos };
        }
        const hijos = limpio.hijos.map((h) =>
          h.id === destinoSlot ? { ...h, multimediaIds: [...h.multimediaIds, archivoId] } : h,
        );
        return { ...limpio, hijos };
      }),
    );
    setSinAsignarMultimedia((prev) => prev.filter((id) => id !== archivoId));
  };

  const asignarMultimediaSuelta = (archivoId: string, grupoId: string) => {
    setSinAsignarMultimedia((prev) => prev.filter((id) => id !== archivoId));
    const archivo = archivoPorId.get(archivoId);
    setGrupos((prev) =>
      prev.map((g) => {
        if (g.id !== grupoId) return g;
        if (archivo?.hijoCarpeta) {
          const { hijos, index } = asegurarSlotObra(g.hijos, archivo.hijoCarpeta);
          if (!hijos[index].multimediaIds.includes(archivoId)) {
            hijos[index].multimediaIds.push(archivoId);
          }
          return { ...g, hijos };
        }
        return { ...g, multimediaIds: [...g.multimediaIds, archivoId] };
      }),
    );
  };

  const renombrarGrupo = (grupoId: string, nombre: string) => {
    setGrupos((prev) => prev.map((g) => (g.id === grupoId ? { ...g, nombre } : g)));
  };

  const renombrarObra = (grupoId: string, hijoId: string, titulo: string) => {
    setGrupos((prev) =>
      prev.map((g) =>
        g.id === grupoId
          ? { ...g, hijos: g.hijos.map((h) => (h.id === hijoId ? { ...h, titulo } : h)) }
          : g,
      ),
    );
  };

  const agregarObraAlGrupo = (grupoId: string) => {
    setGrupos((prev) =>
      prev.map((g) => {
        if (g.id !== grupoId) return g;
        const { hijos } = asegurarSlotObra(g.hijos, `Obra ${g.hijos.length + 1}`);
        return { ...g, hijos };
      }),
    );
  };

  const quitarArchivoDelAnalisis = (archivoId: string, esMultimedia: boolean) => {
    setGrupos((prev) =>
      prev
        .map((g) => {
          if (!esMultimedia) {
            return { ...g, archivoIds: g.archivoIds.filter((id) => id !== archivoId) };
          }
          return quitarMediaDeGrupo(g, archivoId);
        })
        .filter(grupoTieneContenido),
    );
    setSinAsignarMultimedia((prev) => prev.filter((id) => id !== archivoId));
  };

  const volverACarga = () => {
    setFase("carga");
    setGrupos([]);
    setSinAsignarMultimedia([]);
  };

  // ─── Fase 3: generación (una llamada por grupo) ────────────────────

  const handleGenerar = async () => {
    const gruposValidos = grupos.filter((g) => g.archivoIds.length > 0);
    const gruposVacios = grupos.filter((g) => g.archivoIds.length === 0);

    if (gruposVacios.length > 0) {
      toast({
        title: "Algunos grupos no tienen archivos de texto",
        description: `Se omitirán: ${gruposVacios.map((g) => g.nombre).join(", ")}`,
      });
    }
    if (sinAsignarMultimedia.length > 0) {
      toast({
        title: "Hay multimedia sin asignar",
        description: "Esos archivos no se incluirán en ninguna ficha hasta que los asignes a un grupo.",
      });
    }
    if (gruposValidos.length === 0) return;

    setGenerando(true);
    const nuevosResultados: ResultadoFicha[] = [];

    for (const grupo of gruposValidos) {
      // Text files: must have an archivoId (stored in the backend LoteStore).
      const archivosTexto = grupo.archivoIds
        .map((id) => archivoPorId.get(id))
        .filter((a): a is ArchivoProcesado => !!a && a.tipo === "texto" && !!a.archivoId);

      const tipoGrupo = tipoPredominanteGrupo(grupo.archivoIds, archivoPorId);
      const destinoRaiz = destinoRaizDesdeTipo(tipoGrupo);

      type MediaConDestino = { archivo: ArchivoProcesado; destino: MultimediaPayloadItem["destino"]; titulo_destino?: string };
      const mediaConDestino: MediaConDestino[] = [];
      for (const id of grupo.multimediaIds) {
        const archivo = archivoPorId.get(id);
        if (archivo) mediaConDestino.push({ archivo, destino: destinoRaiz });
      }
      for (const hijo of grupo.hijos) {
        for (const id of hijo.multimediaIds) {
          const archivo = archivoPorId.get(id);
          if (archivo) {
            mediaConDestino.push({
              archivo,
              destino: "obra",
              titulo_destino: hijo.titulo,
            });
          }
        }
      }

      const docsPendientes = mediaConDestino
        .map((m) => m.archivo)
        .filter((a) => a.status === "indexando" || (a.docId && a.status !== "listo" && a.status !== "error"));
      if (docsPendientes.length > 0) {
        toast({
          variant: "destructive",
          title: `PDFs aún indexándose en "${grupo.nombre}"`,
          description: "Espera a que terminen o quítalos del grupo antes de generar la ficha.",
        });
        continue;
      }

      const imagenesSinMediaId = mediaConDestino.filter(
        (m) => isImageFile(m.archivo.file.name) && !m.archivo.mediaId
      );
      if (imagenesSinMediaId.length > 0) {
        toast({
          variant: "destructive",
          title: `Imágenes sin subir en "${grupo.nombre}"`,
          description:
            "Hay JPG/PNG asignadas sin media_id. Reintenta la carga o quítalas del grupo antes de generar.",
        });
        continue;
      }

      const documentoIds = [
        ...archivosTexto.filter((a) => a.docId).map((a) => a.docId!),
        ...mediaConDestino
          .filter((m) => m.archivo.docId && m.archivo.status === "listo")
          .map((m) => m.archivo.docId!),
      ];

      const multimediaPayload: MultimediaPayloadItem[] = mediaConDestino.map(
        ({ archivo, destino, titulo_destino }) =>
          payloadDesdeArchivoMedia({
            nombre: archivo.file.name,
            destino,
            titulo_destino,
            docId: archivo.docId,
            mediaId: archivo.mediaId,
            mimeType: archivo.mimeType,
            width: archivo.width,
            height: archivo.height,
            enlace: archivo.enlace,
            tipo: archivo.mediaId ? "imagen" : undefined,
          })
      );

      try {
        const res = await fetch(`${API_URL}/api/generar-ficha-grupo`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            archivo_ids: archivosTexto.filter((a) => a.archivoId).map((a) => a.archivoId!),
            documento_ids: documentoIds,
            multimedia: multimediaPayload,
            modelo,
            nombre_autor: gruposValidos.length === 1 && nombreAutor.trim() ? nombreAutor.trim() : undefined,
          }),
        });

        if (!res.ok) {
          const err = await res.text();
          toast({
            variant: "destructive",
            title: `Error al generar ficha de "${grupo.nombre}"`,
            description: `HTTP ${res.status}: ${err.slice(0, 200)}`,
          });
          continue;
        }

        const data = await res.json();
        nuevosResultados.push({
          grupoNombre: grupo.nombre,
          ficha: data.ficha,
          conflictos: data.conflictos || [],
          archivosFallidos: data.archivos_fallidos || [],
          guardando: false,
          guardado: false,
        });
      } catch (err) {
        toast({
          variant: "destructive",
          title: `No se pudo conectar con el backend ("${grupo.nombre}")`,
          description: String(err),
        });
      }
    }

    setResultados(nuevosResultados);
    setGenerando(false);
    setFase("resultados");
  };

  // ─── Fase 4: revisión de resultados y guardado ──────────────────────

  const handleGuardar = async (index: number) => {
    const resultado = resultados[index];
    if (!resultado) return;

    setResultados((prev) => prev.map((r, i) => (i === index ? { ...r, guardando: true } : r)));

    try {
      const res = await fetch(`${API_URL}/api/guardar-ficha`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ficha: resultado.ficha }),
      });

      const data = await res.json().catch(() => ({}));

      if (!res.ok) {
        toast({
          variant: "destructive",
          title: `Error al guardar ${resultado.grupoNombre}`,
          description: data?.detail ? String(data.detail) : `HTTP ${res.status}`,
        });
        setResultados((prev) => prev.map((r, i) => (i === index ? { ...r, guardando: false } : r)));
        return;
      }

      toast({
        title: "Ficha guardada exitosamente",
        description: `${data.autor || "La ficha"} fue persistida en el grafo (fichaId: ${data.fichaId}).`,
      });
      setResultados((prev) =>
        prev.map((r, i) => (i === index ? { ...r, guardando: false, guardado: true } : r))
      );
    } catch (err) {
      toast({
        variant: "destructive",
        title: "No se pudo conectar con el backend",
        description: String(err),
      });
      setResultados((prev) => prev.map((r, i) => (i === index ? { ...r, guardando: false } : r)));
    }
  };

  const handleVolverAGenerar = () => {
    setFase("carga");
    setArchivos([]);
    setGrupos([]);
    setSinAsignarMultimedia([]);
    setResultados([]);
  };

  const abrirSelectorCarpeta = () => folderInputRef.current?.click();

  // ─── Render ─────────────────────────────────────────────────────────

  if (fase === "resultados") {
    return (
      <div className="space-y-6">
        {resultados.map((resultado, index) => (
          <div key={index} className="rounded-lg border border-border p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 min-w-0">
                <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                <h3 className="text-sm font-semibold text-foreground truncate">{resultado.grupoNombre}</h3>
                {resultado.guardado && (
                  <span className="flex items-center gap-1 text-xs text-green-600 shrink-0">
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Guardada
                  </span>
                )}
              </div>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => navigator.clipboard.writeText(JSON.stringify(resultado.ficha, null, 2))}
              >
                <Copy className="h-3.5 w-3.5 mr-1" />
                Copiar
              </Button>
            </div>

            {resultado.conflictos.length > 0 && (
              <div className="rounded-md border border-amber-300 bg-amber-50 dark:bg-amber-950/30 p-3 space-y-1">
                <div className="flex items-center gap-2 text-amber-700 dark:text-amber-400 text-sm font-medium">
                  <AlertTriangle className="h-4 w-4" />
                  {resultado.conflictos.length} conflicto{resultado.conflictos.length > 1 ? "s" : ""} entre archivos del grupo
                </div>
                <ul className="text-xs text-amber-700 dark:text-amber-400 space-y-0.5 pl-6 list-disc">
                  {resultado.conflictos.map((c, i) => (
                    <li key={i}>
                      <strong>{c.campo}</strong>:{" "}
                      {c.valores.map((v) => `"${v.valor}" (${v.origen})`).join(" vs. ")} — se usó el primero
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {resultado.archivosFallidos.length > 0 && (
              <div className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-xs text-destructive">
                No se pudieron procesar: {resultado.archivosFallidos.map((f) => f.archivo).join(", ")}
              </div>
            )}

            <pre className="bg-muted rounded-md p-4 overflow-x-auto text-xs leading-relaxed text-foreground max-h-[400px] overflow-y-auto">
              <code>{JSON.stringify(resultado.ficha, null, 2)}</code>
            </pre>
            <div className="flex justify-end">
              <Button onClick={() => handleGuardar(index)} disabled={resultado.guardando || resultado.guardado}>
                {resultado.guardando ? (
                  <>
                    <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                    Guardando...
                  </>
                ) : resultado.guardado ? (
                  <>
                    <CheckCircle2 className="mr-2 h-4 w-4" />
                    Guardada
                  </>
                ) : (
                  <>
                    <Save className="mr-2 h-4 w-4" />
                    Guardar ficha
                  </>
                )}
              </Button>
            </div>
          </div>
        ))}

        <div className="flex justify-end">
          <Button variant="outline" onClick={handleVolverAGenerar}>
            <RotateCcw className="mr-2 h-4 w-4" />
            Volver a generar
          </Button>
        </div>
      </div>
    );
  }

  if (fase === "revision") {
    const opcionesDestino = (grupoActualId: string) => grupos.filter((g) => g.id !== grupoActualId);

    return (
      <div className="space-y-6">
        <div className="flex items-center justify-between">
          <button
            onClick={volverACarga}
            className="flex items-center gap-1 text-sm text-muted-foreground hover:text-primary"
          >
            <ArrowLeft className="h-4 w-4" />
            Volver a cargar archivos
          </button>
          <span className="text-sm text-muted-foreground">
            {grupos.length} ficha{grupos.length !== 1 ? "s" : ""} propuesta{grupos.length !== 1 ? "s" : ""}
          </span>
        </div>

        <p className="text-sm text-muted-foreground">
          Revisa cómo se agruparon los archivos antes de generar. Cada grupo se convertirá en{" "}
          <strong>una sola ficha</strong>. El multimedia de la raíz queda en el autor (o mito/revista); el de
          cada subcarpeta/obra se liga a ese libro. Usa &quot;Nivel&quot; para mover media entre raíz y obras.
        </p>

        {grupos.length === 1 && (
          <div className="space-y-2 max-w-sm">
            <Label htmlFor="nombre-autor">Nombre del autor (opcional)</Label>
            <Input
              id="nombre-autor"
              value={nombreAutor}
              onChange={(e) => setNombreAutor(e.target.value)}
              placeholder="Ej: Ramón Isidro Montes"
            />
            <p className="text-xs text-muted-foreground">Respaldo si la IA no logra identificar el nombre.</p>
          </div>
        )}

        <div className="space-y-4">
          {grupos.map((grupo) => (
            <div key={grupo.id} className="rounded-lg border border-border p-4 space-y-3">
              <div className="flex items-center gap-2 flex-wrap">
                <Input
                  value={grupo.nombre}
                  onChange={(e) => renombrarGrupo(grupo.id, e.target.value)}
                  className="max-w-xs font-medium"
                />
                <Badge variant={grupo.origen === "carpeta" ? "default" : "secondary"}>
                  {grupo.origen === "carpeta" ? "Carpeta" : grupo.origen === "propuesto" ? "Detectado" : "Individual"}
                </Badge>
                {(() => {
                  const tipo = tipoPredominanteGrupo(grupo.archivoIds, archivoPorId);
                  return tipo ? (
                    <Badge variant="outline" className="text-[10px]">
                      {TIPO_LABELS[tipo] ?? tipo}
                    </Badge>
                  ) : null;
                })()}
              </div>

              <div className="space-y-1.5">
                {grupo.archivoIds.map((id) => {
                  const archivo = archivoPorId.get(id);
                  if (!archivo) return null;
                  return (
                    <div key={id} className="flex items-center justify-between gap-2 py-1.5 px-3 rounded-md bg-muted/50">
                      <div className="flex items-center gap-2 min-w-0">
                        <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                        <span className="text-sm truncate max-w-[160px]">{archivo.file.name}</span>
                        {archivo.tipoDetectado && archivo.tipoDetectado !== "desconocido" && (
                          <Badge variant="secondary" className="text-[10px] shrink-0">
                            {TIPO_LABELS[archivo.tipoDetectado] ?? archivo.tipoDetectado}
                          </Badge>
                        )}
                      </div>
                      <div className="flex items-center gap-1 shrink-0">
                        <Select onValueChange={(v) => moverArchivo(id, false, v)}>
                          <SelectTrigger className="h-7 w-[140px] text-xs">
                            <SelectValue placeholder="Mover a..." />
                          </SelectTrigger>
                          <SelectContent>
                            {opcionesDestino(grupo.id).map((g) => (
                              <SelectItem key={g.id} value={g.id}>
                                {g.nombre}
                              </SelectItem>
                            ))}
                            <SelectItem value={NUEVO_GRUPO}>Nuevo grupo</SelectItem>
                          </SelectContent>
                        </Select>
                        <button
                          onClick={() => quitarArchivoDelAnalisis(id, false)}
                          className="text-muted-foreground hover:text-destructive"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  );
                })}

                <div className="pt-2 space-y-1.5">
                  <p className="text-xs font-medium text-muted-foreground">Multimedia del autor / raíz</p>
                  {grupo.multimediaIds.length === 0 && (
                    <p className="text-xs text-muted-foreground/80 pl-1">Sin multimedia a nivel raíz.</p>
                  )}
                  {grupo.multimediaIds.map((id) => {
                    const archivo = archivoPorId.get(id);
                    if (!archivo) return null;
                    return (
                      <div
                        key={id}
                        className="flex items-center justify-between gap-2 py-1.5 px-3 rounded-md bg-muted/30 border border-dashed border-border"
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          {iconoMultimedia(archivo.file.name)}
                          <span className="text-sm truncate max-w-[180px]">{archivo.file.name}</span>
                          <Badge variant="outline" className="text-[10px]">
                            raíz
                          </Badge>
                        </div>
                        <div className="flex items-center gap-1 shrink-0">
                          <Select onValueChange={(v) => moverMediaEnGrupo(grupo.id, id, v)}>
                            <SelectTrigger className="h-7 w-[130px] text-xs">
                              <SelectValue placeholder="Nivel..." />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value={DESTINO_RAIZ}>Raíz del grupo</SelectItem>
                              {grupo.hijos.map((h) => (
                                <SelectItem key={h.id} value={h.id}>
                                  Obra: {h.titulo}
                                </SelectItem>
                              ))}
                              <SelectItem value={NUEVA_OBRA}>Nueva obra…</SelectItem>
                            </SelectContent>
                          </Select>
                          <Select onValueChange={(v) => moverArchivo(id, true, v)}>
                            <SelectTrigger className="h-7 w-[120px] text-xs">
                              <SelectValue placeholder="Grupo..." />
                            </SelectTrigger>
                            <SelectContent>
                              {opcionesDestino(grupo.id).map((g) => (
                                <SelectItem key={g.id} value={g.id}>
                                  {g.nombre}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                          <button
                            onClick={() => quitarArchivoDelAnalisis(id, true)}
                            className="text-muted-foreground hover:text-destructive"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>

                <div className="pt-2 space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-xs font-medium text-muted-foreground">Obras (multimedia del libro)</p>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 text-xs"
                      onClick={() => agregarObraAlGrupo(grupo.id)}
                    >
                      <Plus className="h-3.5 w-3.5 mr-1" />
                      Añadir obra
                    </Button>
                  </div>
                  {grupo.hijos.length === 0 && (
                    <p className="text-xs text-muted-foreground/80 pl-1">
                      Sin obras. Subcarpetas tipo Autor/Libro/… crean slots automáticamente.
                    </p>
                  )}
                  {grupo.hijos.map((hijo) => (
                    <div key={hijo.id} className="rounded-md border border-border/80 p-2.5 space-y-1.5 bg-background/40">
                      <div className="flex items-center gap-2">
                        <BookOpen className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                        <Input
                          value={hijo.titulo}
                          onChange={(e) => renombrarObra(grupo.id, hijo.id, e.target.value)}
                          className="h-7 max-w-xs text-sm"
                        />
                        <Badge variant="secondary" className="text-[10px]">
                          obra
                        </Badge>
                      </div>
                      {hijo.multimediaIds.length === 0 && (
                        <p className="text-xs text-muted-foreground pl-5">Sin multimedia en esta obra.</p>
                      )}
                      {hijo.multimediaIds.map((id) => {
                        const archivo = archivoPorId.get(id);
                        if (!archivo) return null;
                        return (
                          <div
                            key={id}
                            className="flex items-center justify-between gap-2 py-1.5 px-3 rounded-md bg-muted/30 border border-dashed border-border ml-2"
                          >
                            <div className="flex items-center gap-2 min-w-0">
                              {iconoMultimedia(archivo.file.name)}
                              <span className="text-sm truncate max-w-[180px]">{archivo.file.name}</span>
                              <Badge variant="outline" className="text-[10px]">
                                libro
                              </Badge>
                            </div>
                            <div className="flex items-center gap-1 shrink-0">
                              <Select onValueChange={(v) => moverMediaEnGrupo(grupo.id, id, v)}>
                                <SelectTrigger className="h-7 w-[130px] text-xs">
                                  <SelectValue placeholder="Nivel..." />
                                </SelectTrigger>
                                <SelectContent>
                                  <SelectItem value={DESTINO_RAIZ}>Raíz del grupo</SelectItem>
                                  {grupo.hijos.map((h) => (
                                    <SelectItem key={h.id} value={h.id}>
                                      Obra: {h.titulo}
                                    </SelectItem>
                                  ))}
                                  <SelectItem value={NUEVA_OBRA}>Nueva obra…</SelectItem>
                                </SelectContent>
                              </Select>
                              <button
                                onClick={() => quitarArchivoDelAnalisis(id, true)}
                                className="text-muted-foreground hover:text-destructive"
                              >
                                <X className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  ))}
                </div>

                {grupo.archivoIds.length === 0 && (
                  <p className="text-xs text-amber-600">
                    Este grupo no tiene archivos de texto: no se generará ninguna ficha para él.
                  </p>
                )}
              </div>
            </div>
          ))}
        </div>

        {sinAsignarMultimedia.length > 0 && (
          <div className="rounded-lg border border-dashed border-amber-400 p-4 space-y-2">
            <div className="flex items-center gap-2 text-amber-700 dark:text-amber-400 text-sm font-medium">
              <AlertTriangle className="h-4 w-4" />
              Multimedia sin asignar
            </div>
            {sinAsignarMultimedia.map((id) => {
              const archivo = archivoPorId.get(id);
              if (!archivo) return null;
              return (
                <div key={id} className="flex items-center justify-between gap-2 py-1.5 px-3 rounded-md bg-muted/50">
                  <div className="flex items-center gap-2 min-w-0">
                    {iconoMultimedia(archivo.file.name)}
                    <span className="text-sm truncate max-w-[220px]">{archivo.file.name}</span>
                  </div>
                  <Select onValueChange={(v) => asignarMultimediaSuelta(id, v)}>
                    <SelectTrigger className="h-7 w-[160px] text-xs">
                      <SelectValue placeholder="Asignar a grupo..." />
                    </SelectTrigger>
                    <SelectContent>
                      {grupos.map((g) => (
                        <SelectItem key={g.id} value={g.id}>
                          {g.nombre}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              );
            })}
          </div>
        )}

        <Button onClick={handleGenerar} disabled={generando} className="w-full justify-center">
          {generando ? (
            <>
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              Generando fichas...
            </>
          ) : (
            `Generar ${grupos.filter((g) => g.archivoIds.length > 0).length} ficha${
              grupos.filter((g) => g.archivoIds.length > 0).length !== 1 ? "s" : ""
            }`
          )}
        </Button>
      </div>
    );
  }

  // fase === "carga"
  return (
    <div className="space-y-6">
      <div className="space-y-2 max-w-xs">
        <Label htmlFor="modelo">Modelo de IA</Label>
        <Select value={modelo} onValueChange={setModelo}>
          <SelectTrigger id="modelo">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {MODELOS.map((m) => (
              <SelectItem key={m.id} value={m.id}>
                {m.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={handleDrop}
        onClick={() => inputRef.current?.click()}
        className={`rounded-lg border-2 border-dashed p-10 text-center transition-all cursor-pointer ${
          dragOver ? "border-primary bg-primary/5 scale-[1.01]" : "border-border hover:border-primary/50"
        }`}
      >
        {/* stopPropagation: el click() programático sobre el input burbujea al div
            contenedor (que también abre el selector), causando doble diálogo. */}
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={getSupportedExtensions().join(",")}
          onChange={handleFileInput}
          onClick={(e) => e.stopPropagation()}
          className="hidden"
        />
        <input
          ref={folderInputRef}
          type="file"
          multiple
          onChange={handleFileInput}
          onClick={(e) => e.stopPropagation()}
          className="hidden"
          {...({ webkitdirectory: "true", directory: "true" } as Record<string, string>)}
        />
        {dragOver ? (
          <FolderOpen className="h-10 w-10 mx-auto mb-3 text-primary" />
        ) : (
          <Upload className="h-10 w-10 mx-auto mb-3 text-muted-foreground" />
        )}
        <p className="text-foreground font-medium">
          {dragOver ? "Suelta los archivos o carpetas aquí" : "Arrastra archivos o carpetas, o haz clic para seleccionar"}
        </p>
        <p className="text-muted-foreground text-sm mt-2">Formatos: {getSupportedExtensions().join(", ")}</p>
        <p className="text-muted-foreground text-xs mt-1">
          Una subcarpeta = una ficha. Archivos sueltos del mismo autor se agrupan automáticamente (con confirmación).
        </p>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="mt-4"
          onClick={(e) => {
            e.stopPropagation();
            abrirSelectorCarpeta();
          }}
        >
          <FolderInput className="mr-2 h-4 w-4" />
          Seleccionar carpeta
        </Button>
      </div>

      {archivos.length > 0 && (
        <div className="rounded-lg border border-border p-4 space-y-2">
          <div className="flex items-center justify-between mb-2">
            <span className="text-sm font-medium text-foreground">
              {archivos.length} archivo{archivos.length > 1 ? "s" : ""} cargado{archivos.length > 1 ? "s" : ""}
            </span>
            <button onClick={() => setArchivos([])} className="text-xs text-muted-foreground hover:text-primary">
              Limpiar todo
            </button>
          </div>
          {archivos.map((entry) => (
            <div key={entry.id} className="py-2 px-3 rounded-md bg-muted/50">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 min-w-0">
                  {(entry.status === "procesando" || entry.status === "indexando") && (
                    <Loader2 className="h-4 w-4 shrink-0 animate-spin text-muted-foreground" />
                  )}
                  {entry.status === "listo" && entry.tipo === "texto" && (
                    <FileText className="h-4 w-4 shrink-0 text-green-600" />
                  )}
                  {entry.status === "listo" && entry.tipo === "multimedia" && iconoMultimedia(entry.file.name)}
                  {entry.status === "error" && <X className="h-4 w-4 shrink-0 text-destructive" />}
                  <span className="text-sm text-foreground truncate max-w-[180px]">{entry.rutaRelativa}</span>
                  <span className="text-xs text-muted-foreground shrink-0">
                    ({(entry.file.size / 1024).toFixed(1)} KB)
                  </span>
                  {entry.carpeta && (
                    <Badge variant="outline" className="text-[10px] shrink-0">
                      {entry.carpeta}
                    </Badge>
                  )}
                  {entry.tipoDetectado && entry.tipoDetectado !== "desconocido" && (
                    <Badge variant="secondary" className="text-[10px] shrink-0">
                      {TIPO_LABELS[entry.tipoDetectado] ?? entry.tipoDetectado}
                    </Badge>
                  )}
                  {entry.docId && entry.status === "listo" && (
                    <Badge variant="outline" className="text-[10px] shrink-0 text-green-700 border-green-500">
                      indexado
                      {entry.nChunks != null ? ` · ${entry.nChunks} chunks` : ""}
                      {entry.totalPaginas != null ? ` · ${entry.totalPaginas}p` : ""}
                    </Badge>
                  )}
                  {entry.mediaId && entry.status === "listo" && (
                    <Badge variant="outline" className="text-[10px] shrink-0 text-green-700 border-green-500">
                      imagen
                      {entry.width && entry.height ? ` · ${entry.width}×${entry.height}` : ""}
                      {entry.deduplicated ? " · dedup" : ""}
                    </Badge>
                  )}
                  {entry.status === "indexando" && (
                    <Badge variant="outline" className="text-[10px] shrink-0 text-amber-600 border-amber-400">
                      indexando {entry.progressPct != null ? `${Math.round(entry.progressPct)}%` : ""}
                    </Badge>
                  )}
                  {entry.sugerencia && !entry.docId && !entry.mediaId && (
                    <Badge variant="outline" className="text-[10px] shrink-0 text-amber-600 border-amber-400">
                      {entry.tipo === "texto" ? "indexable" : "sin OCR"}
                    </Badge>
                  )}
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  {entry.status === "error" && entry.jobId && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="h-7 text-xs"
                      onClick={() => reintentarPdf(entry.id)}
                    >
                      Reintentar
                    </Button>
                  )}
                  {entry.status === "error" &&
                    !entry.jobId &&
                    isImageFile(entry.file.name) && (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-7 text-xs"
                        onClick={() => reintentarImagen(entry.id)}
                      >
                        Reintentar
                      </Button>
                    )}
                  <button onClick={() => removeArchivo(entry.id)} className="text-muted-foreground hover:text-destructive">
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </div>
              {entry.status === "error" && entry.error && (
                <p className="text-xs text-destructive mt-1 pl-6">{entry.error}</p>
              )}
              {entry.sugerencia && !entry.error && (
                <p className="text-xs text-amber-600 dark:text-amber-400 mt-1 pl-6">{entry.sugerencia}</p>
              )}
            </div>
          ))}
        </div>
      )}

      {(pdfsPendientes.length > 0 ||
        pdfsFallidos.length > 0 ||
        imagenesPendientes.length > 0 ||
        imagenesFallidas.length > 0) && (
        <p className="text-xs text-muted-foreground">
          {pdfsPendientes.length > 0 &&
            `${pdfsPendientes.length} PDF(s) indexándose — espera antes de continuar. `}
          {pdfsFallidos.length > 0 &&
            `${pdfsFallidos.length} PDF(s) con fallo recuperable — usa Reintentar. `}
          {imagenesPendientes.length > 0 &&
            `${imagenesPendientes.length} imagen(es) subiendo… `}
          {imagenesFallidas.length > 0 &&
            `${imagenesFallidas.length} imagen(es) con error — usa Reintentar.`}
        </p>
      )}

      <Button
        onClick={handleAnalizarAgrupacion}
        disabled={archivosTextoListos.length === 0 || hayArchivosProcesando || analizando}
        className="w-full justify-center"
      >
        {analizando ? (
          <>
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            Analizando agrupación...
          </>
        ) : (
          "Continuar"
        )}
      </Button>
    </div>
  );
}
