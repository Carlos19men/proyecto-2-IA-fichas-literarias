import { describe, expect, it } from "vitest";
import { enrichMarkdownForDisplay, normalizeChatText } from "./format-chat-text";

describe("normalizeChatText", () => {
  it("pone cada viñeta en su propia línea y la convierte a lista md", () => {
    const raw =
      "Lista de obras: • 'El cocuyo' • 'Montes' y fragmentos.";
    const out = normalizeChatText(raw);
    expect(out).toContain("Lista de obras:\n- 'El cocuyo'\n- 'Montes'");
  });

  it("respeta saltos ya presentes y convierte • a -", () => {
    const raw = "Intro.\n\n• Uno\n• Dos";
    expect(normalizeChatText(raw)).toBe("Intro.\n\n- Uno\n- Dos");
  });

  it("normaliza listas con guion", () => {
    const raw = 'Obras: - "Casa" - "Vértice"';
    const out = normalizeChatText(raw);
    expect(out.split("\n").length).toBeGreaterThanOrEqual(3);
    expect(out).toMatch(/-\s*"Casa"/);
  });

  it("enriquece títulos entre comillas a negrita", () => {
    const out = enrichMarkdownForDisplay(
      'Destaca "Los piratas de la sabana" y «El cocuyo».',
    );
    expect(out).toContain("**Los piratas de la sabana**");
    expect(out).toContain("**El cocuyo**");
  });
});
