import { describe, expect, it } from "vitest";
import { isImageFile, isMediaFile, isSupported } from "@/lib/file-converters";
import { payloadDesdeArchivoMedia } from "@/lib/hierarchical-grouping";
import { resolveApiUrl } from "@/lib/api-url";

describe("isImageFile", () => {
  it("acepta jpg jpeg png", () => {
    expect(isImageFile("a.jpg")).toBe(true);
    expect(isImageFile("b.JPEG")).toBe(true);
    expect(isImageFile("c.png")).toBe(true);
  });

  it("rechaza otros multimedia y documentos", () => {
    expect(isImageFile("x.mp3")).toBe(false);
    expect(isImageFile("x.mp4")).toBe(false);
    expect(isImageFile("x.pdf")).toBe(false);
    expect(isImageFile("x.docx")).toBe(false);
  });
});

describe("isSupported jpeg", () => {
  it("incluye .jpeg", () => {
    expect(isSupported("retrato.jpeg")).toBe(true);
    expect(isMediaFile("retrato.jpeg")).toBe(true);
  });
});

describe("resolveApiUrl", () => {
  it("deja absolutas igual", () => {
    expect(resolveApiUrl("https://cdn.example.com/a.jpg")).toBe(
      "https://cdn.example.com/a.jpg"
    );
  });

  it("prefija rutas relativas", () => {
    expect(resolveApiUrl("/api/multimedia/IMG_x/archivo", "http://localhost:8000")).toBe(
      "http://localhost:8000/api/multimedia/IMG_x/archivo"
    );
  });

  it("tolera slash final en base", () => {
    expect(resolveApiUrl("/api/x", "http://localhost:8000/")).toBe(
      "http://localhost:8000/api/x"
    );
  });

  it("vacío queda vacío", () => {
    expect(resolveApiUrl("")).toBe("");
  });
});

describe("payloadDesdeArchivoMedia", () => {
  it("propaga media_id y metadatos de imagen", () => {
    const item = payloadDesdeArchivoMedia({
      nombre: "portada.png",
      destino: "obra",
      titulo_destino: "Gemas",
      mediaId: "IMG_abc",
      mimeType: "image/png",
      width: 100,
      height: 200,
      enlace: "/api/multimedia/IMG_abc/archivo",
    });
    expect(item).toEqual({
      nombre: "portada.png",
      tipo: "imagen",
      destino: "obra",
      titulo_destino: "Gemas",
      media_id: "IMG_abc",
      mime_type: "image/png",
      width: 100,
      height: 200,
      enlace: "/api/multimedia/IMG_abc/archivo",
    });
  });

  it("PDF solo lleva doc_id", () => {
    const item = payloadDesdeArchivoMedia({
      nombre: "libro.pdf",
      destino: "obra",
      docId: "PDF_xyz",
    });
    expect(item.media_id).toBeUndefined();
    expect(item.doc_id).toBe("PDF_xyz");
    expect(item.tipo).toBeUndefined();
  });
});
