"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkBreaks from "remark-breaks";
import { enrichMarkdownForDisplay } from "@/lib/format-chat-text";

interface AssistantMarkdownProps {
  text: string;
  className?: string;
}

/**
 * Renderiza respuestas del asistente con Markdown (negritas, listas, enlaces).
 * Primero normaliza viñetas y resalta títulos entre comillas.
 */
export function AssistantMarkdown({ text, className }: AssistantMarkdownProps) {
  const source = enrichMarkdownForDisplay(text || "");

  return (
    <div className={`assistant-md${className ? ` ${className}` : ""}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkBreaks]}
        components={{
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noopener noreferrer">
              {children}
            </a>
          ),
        }}
      >
        {source}
      </ReactMarkdown>
    </div>
  );
}
