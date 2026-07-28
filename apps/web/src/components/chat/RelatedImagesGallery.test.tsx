import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, fireEvent } from "@testing-library/react";
import { RelatedImagesGallery } from "@/components/chat/RelatedImagesGallery";
import type { ChatImagenRelacionada } from "@/lib/conversations";

afterEach(() => cleanup());

const sample: ChatImagenRelacionada[] = [
  {
    id: "MEDIA_1",
    url: "/api/multimedia/IMG_aaa/archivo",
    nombre: "portada.png",
    entidad_tipo: "Obra",
    entidad_nombre: "Los piratas de la sabana",
    width: 100,
    height: 120,
  },
  {
    id: "MEDIA_2",
    url: "https://cdn.example.com/retrato.jpg",
    nombre: "retrato.jpg",
    entidad_tipo: "Autor",
    entidad_nombre: "Celestino Peraza",
  },
];

describe("RelatedImagesGallery", () => {
  it("no renderiza nada si la lista está vacía", () => {
    const { container } = render(<RelatedImagesGallery images={[]} />);
    expect(container.firstChild).toBeNull();
  });

  it("muestra miniaturas y abre lightbox", () => {
    render(<RelatedImagesGallery images={sample} />);
    expect(screen.getByText("Imágenes relacionadas")).toBeInTheDocument();
    const thumbs = screen.getAllByRole("button", { name: /portada|retrato|piratas|Celestino/i });
    expect(thumbs.length).toBeGreaterThanOrEqual(2);

    fireEvent.click(thumbs[0]);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByLabelText("Cerrar")).toBeInTheDocument();
  });

  it("cierra el lightbox con Escape", () => {
    render(<RelatedImagesGallery images={sample} />);
    fireEvent.click(screen.getAllByRole("button", { name: /portada/i })[0]);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
