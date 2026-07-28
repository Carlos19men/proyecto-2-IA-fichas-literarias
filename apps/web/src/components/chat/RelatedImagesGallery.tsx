"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { ChatImagenRelacionada } from "@/lib/conversations";
import { resolveApiUrl } from "@/lib/api-url";

interface RelatedImagesGalleryProps {
  images: ChatImagenRelacionada[];
}

export function RelatedImagesGallery({ images }: RelatedImagesGalleryProps) {
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(0);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  const count = images.length;
  const current = count > 0 ? images[Math.min(index, count - 1)] : null;

  const close = useCallback(() => setOpen(false), []);
  const goPrev = useCallback(() => {
    setIndex((i) => (count === 0 ? 0 : (i - 1 + count) % count));
  }, [count]);
  const goNext = useCallback(() => {
    setIndex((i) => (count === 0 ? 0 : (i + 1) % count));
  }, [count]);

  useEffect(() => {
    if (!open) return;
    closeBtnRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
      if (e.key === "ArrowLeft") goPrev();
      if (e.key === "ArrowRight") goNext();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, close, goPrev, goNext]);

  if (!images.length) return null;

  return (
    <div className="flex flex-col gap-2" style={{ maxWidth: "85%" }}>
      <span style={{ fontSize: "0.75rem", color: "var(--color-text-muted)", fontWeight: 500 }}>
        Imágenes relacionadas
      </span>
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(96px, 1fr))",
          gap: 8,
        }}
      >
        {images.map((img, i) => {
          const src = resolveApiUrl(img.url);
          const alt = img.nombre || img.entidad_nombre || "Imagen relacionada";
          return (
            <button
              key={`${img.id}-${i}`}
              type="button"
              onClick={() => {
                setIndex(i);
                setOpen(true);
              }}
              style={{
                border: "1px solid var(--color-border)",
                borderRadius: 8,
                overflow: "hidden",
                background: "var(--color-bg-card)",
                padding: 0,
                cursor: "pointer",
                textAlign: "left",
              }}
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={src}
                alt={alt}
                style={{
                  width: "100%",
                  aspectRatio:
                    img.width && img.height ? `${img.width} / ${img.height}` : "1 / 1",
                  objectFit: "cover",
                  display: "block",
                  background: "var(--color-bg-secondary)",
                }}
              />
              {img.entidad_nombre && (
                <div
                  style={{
                    fontSize: "0.65rem",
                    padding: "4px 6px",
                    color: "var(--color-text-muted)",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  {img.entidad_nombre}
                </div>
              )}
            </button>
          );
        })}
      </div>

      {open && current && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={current.nombre || current.entidad_nombre || "Imagen relacionada"}
          className="fixed inset-0 z-50 flex items-center justify-center"
          style={{ background: "rgba(0,0,0,0.85)" }}
          onClick={close}
        >
          <div
            className="relative rounded-2xl overflow-hidden"
            onClick={(e) => e.stopPropagation()}
            style={{ maxWidth: 700, width: "90%", background: "var(--color-bg-card)" }}
          >
            <div
              className="flex justify-between items-center p-4"
              style={{ borderBottom: "1px solid var(--color-border)" }}
            >
              <span
                className="font-playfair font-bold"
                style={{ color: "var(--color-text-primary)", fontSize: "0.95rem" }}
              >
                {current.nombre || current.entidad_nombre || "Imagen relacionada"}
              </span>
              <button
                ref={closeBtnRef}
                type="button"
                onClick={close}
                aria-label="Cerrar"
                style={{
                  background: "none",
                  border: "none",
                  cursor: "pointer",
                  color: "var(--color-text-muted)",
                  fontSize: 20,
                }}
              >
                ✕
              </button>
            </div>

            <div
              className="flex justify-center items-center p-4 gap-2"
              style={{ minHeight: 300, background: "var(--color-bg-secondary)" }}
            >
              {count > 1 && (
                <button
                  type="button"
                  onClick={goPrev}
                  aria-label="Imagen anterior"
                  style={{
                    background: "var(--color-bg-card)",
                    border: "1px solid var(--color-border)",
                    borderRadius: 8,
                    padding: "8px 12px",
                    cursor: "pointer",
                    color: "var(--color-text-primary)",
                  }}
                >
                  ‹
                </button>
              )}
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={resolveApiUrl(current.url)}
                alt={current.nombre || current.entidad_nombre || "Imagen relacionada"}
                style={{ maxHeight: 400, maxWidth: "100%", borderRadius: 8, objectFit: "contain" }}
              />
              {count > 1 && (
                <button
                  type="button"
                  onClick={goNext}
                  aria-label="Imagen siguiente"
                  style={{
                    background: "var(--color-bg-card)",
                    border: "1px solid var(--color-border)",
                    borderRadius: 8,
                    padding: "8px 12px",
                    cursor: "pointer",
                    color: "var(--color-text-primary)",
                  }}
                >
                  ›
                </button>
              )}
            </div>

            <div
              className="px-4 pb-4"
              style={{ fontSize: "0.75rem", color: "var(--color-text-muted)" }}
              aria-live="polite"
            >
              {count > 1 ? `${index + 1} de ${count}` : null}
              {current.entidad_nombre
                ? `${count > 1 ? " · " : ""}${current.entidad_tipo ? `${current.entidad_tipo}: ` : ""}${current.entidad_nombre}`
                : null}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
