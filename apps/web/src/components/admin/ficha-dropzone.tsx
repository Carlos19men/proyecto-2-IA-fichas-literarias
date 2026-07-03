"use client";

import { useCallback, useRef, useState } from "react";
import { fileToText, isSupported, getSupportedExtensions } from "@/lib/file-converters";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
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
  CheckCircle2,
} from "lucide-react";

const MODELOS = [
  { id: "llama3", label: "Llama 3 (8B)" },
  { id: "llama3:70b", label: "Llama 3 (70B)" },
  { id: "qwen2.5:7b", label: "Qwen 2.5 (7B)" },
  { id: "qwen2.5:3b", label: "Qwen 2.5 (3B)" },
];

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface FileEntry {
  file: File;
  text: string | null;
  status: "pending" | "converting" | "ready" | "error";
  error?: string;
}

interface ResultadoFicha {
  fileName: string;
  ficha: Record<string, unknown>;
  guardando: boolean;
  guardado: boolean;
}

export function FichaDropzone() {
  const { toast } = useToast();

  const [nombreAutor, setNombreAutor] = useState("");
  const [files, setFiles] = useState<FileEntry[]>([]);
  const [modelo, setModelo] = useState(MODELOS[0].id);
  const [dragOver, setDragOver] = useState(false);
  const [generando, setGenerando] = useState(false);
  const [resultados, setResultados] = useState<ResultadoFicha[]>([]);
  const inputRef = useRef<HTMLInputElement>(null);

  const processFiles = useCallback((newFiles: File[]) => {
    const valid = newFiles.filter((f) => isSupported(f.name));
    if (valid.length === 0) return;

    const entries: FileEntry[] = valid.map((f) => ({
      file: f,
      text: null,
      status: "converting" as const,
    }));

    setFiles((prev) => [...prev, ...entries]);

    valid.forEach(async (f) => {
      try {
        const text = await fileToText(f);
        setFiles((prev) =>
          prev.map((entry) => (entry.file === f ? { ...entry, text, status: "ready" as const } : entry))
        );
      } catch (err) {
        setFiles((prev) =>
          prev.map((entry) =>
            entry.file === f
              ? { ...entry, status: "error" as const, error: err instanceof Error ? err.message : String(err) }
              : entry
          )
        );
      }
    });
  }, []);

  const handleDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      setDragOver(false);
      processFiles(Array.from(e.dataTransfer.files));
    },
    [processFiles]
  );

  const handleFileInput = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      if (e.target.files) processFiles(Array.from(e.target.files));
    },
    [processFiles]
  );

  const removeFile = (index: number) => {
    setFiles((prev) => prev.filter((_, i) => i !== index));
  };

  const readyFiles = files.filter((f) => f.status === "ready" && f.text);
  const readyCount = readyFiles.length;
  const variosArchivos = readyCount > 1;

  const handleGenerar = async () => {
    if (readyCount === 0) return;

    setGenerando(true);
    setResultados([]);

    // Cada archivo se procesa por separado -> una ficha por archivo (evita mezclar autores).
    // nombre_autor solo aplica cuando hay un único archivo.
    const nuevos: ResultadoFicha[] = [];
    for (const entry of readyFiles) {
      try {
        const res = await fetch(`${API_URL}/api/generar-ficha`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            texto: entry.text,
            modelo,
            nombre_autor: !variosArchivos && nombreAutor.trim() ? nombreAutor.trim() : undefined,
          }),
        });

        if (!res.ok) {
          const err = await res.text();
          toast({
            variant: "destructive",
            title: `Error al generar ficha de ${entry.file.name}`,
            description: `HTTP ${res.status}: ${err.slice(0, 200)}`,
          });
          continue;
        }

        const ficha = await res.json();
        nuevos.push({ fileName: entry.file.name, ficha, guardando: false, guardado: false });
      } catch (err) {
        toast({
          variant: "destructive",
          title: `No se pudo conectar con el backend (${entry.file.name})`,
          description: String(err),
        });
      }
    }

    setResultados(nuevos);
    setGenerando(false);
  };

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
          title: `Error al guardar ${resultado.fileName}`,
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
    setResultados([]);
  };

  return (
    <div className="space-y-6">
      {/* Nombre del autor */}
      <div className="space-y-2">
        <Label htmlFor="nombre-autor">Nombre del autor (opcional)</Label>
        <Input
          id="nombre-autor"
          value={nombreAutor}
          onChange={(e) => setNombreAutor(e.target.value)}
          placeholder="Ej: Ramón Isidro Montes"
          disabled={resultados.length > 0}
        />
        <p className="text-sm text-muted-foreground">
          Se usa como respaldo si la IA no logra identificar el nombre del autor. Solo aplica cuando cargas un único archivo.
        </p>
      </div>

      {resultados.length === 0 && (
        <>
          {/* Selector de modelo */}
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

          {/* Drag & Drop Zone */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={handleDrop}
            onClick={() => inputRef.current?.click()}
            className={`rounded-lg border-2 border-dashed p-10 text-center transition-all cursor-pointer ${
              dragOver
                ? "border-primary bg-primary/5 scale-[1.01]"
                : "border-border hover:border-primary/50"
            }`}
          >
            <input
              ref={inputRef}
              type="file"
              multiple
              accept={getSupportedExtensions().join(",")}
              onChange={handleFileInput}
              className="hidden"
            />
            {dragOver ? (
              <FolderOpen className="h-10 w-10 mx-auto mb-3 text-primary" />
            ) : (
              <Upload className="h-10 w-10 mx-auto mb-3 text-muted-foreground" />
            )}
            <p className="text-foreground font-medium">
              {dragOver ? "Suelta los archivos aquí" : "Arrastra archivos o haz clic para seleccionar"}
            </p>
            <p className="text-muted-foreground text-sm mt-2">
              Formatos: {getSupportedExtensions().join(", ")}
            </p>
            <p className="text-muted-foreground text-xs mt-1">
              Cada archivo se procesa por separado (una ficha por archivo).
            </p>
          </div>

          {/* Lista de archivos */}
          {files.length > 0 && (
            <div className="rounded-lg border border-border p-4 space-y-2">
              <div className="flex items-center justify-between mb-2">
                <span className="text-sm font-medium text-foreground">
                  {files.length} archivo{files.length > 1 ? "s" : ""} cargado{files.length > 1 ? "s" : ""}
                </span>
                <button
                  onClick={() => setFiles([])}
                  className="text-xs text-muted-foreground hover:text-primary"
                >
                  Limpiar todo
                </button>
              </div>
              {files.map((entry, idx) => (
                <div key={idx} className="py-2 px-3 rounded-md bg-muted/50">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2 min-w-0">
                      {entry.status === "converting" && (
                        <Loader2 className="h-4 w-4 shrink-0 animate-spin text-muted-foreground" />
                      )}
                      {entry.status === "ready" && <FileText className="h-4 w-4 shrink-0 text-green-600" />}
                      {entry.status === "error" && <X className="h-4 w-4 shrink-0 text-destructive" />}
                      <span className="text-sm text-foreground truncate max-w-[240px]">{entry.file.name}</span>
                      <span className="text-xs text-muted-foreground shrink-0">
                        ({(entry.file.size / 1024).toFixed(1)} KB)
                      </span>
                    </div>
                    <button
                      onClick={() => removeFile(idx)}
                      className="text-muted-foreground hover:text-destructive shrink-0"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  </div>
                  {entry.status === "error" && entry.error && (
                    <p className="text-xs text-destructive mt-1 pl-6">{entry.error}</p>
                  )}
                </div>
              ))}
            </div>
          )}

          {/* Botón Generar */}
          <Button
            onClick={handleGenerar}
            disabled={readyCount === 0 || generando}
            className="w-full justify-center"
          >
            {generando ? (
              <>
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                Generando {readyCount} ficha{readyCount !== 1 ? "s" : ""}...
              </>
            ) : (
              `Generar ${readyCount} ficha${readyCount !== 1 ? "s" : ""}`
            )}
          </Button>
        </>
      )}

      {/* Resultados: una ficha por archivo */}
      {resultados.length > 0 && (
        <div className="space-y-6">
          {resultados.map((resultado, index) => (
            <div key={index} className="rounded-lg border border-border p-4 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 min-w-0">
                  <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                  <h3 className="text-sm font-semibold text-foreground truncate">{resultado.fileName}</h3>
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
      )}
    </div>
  );
}
