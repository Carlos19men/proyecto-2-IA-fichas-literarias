"use client";

import { useState, Suspense, useCallback, useRef, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Sidebar } from "@/components/chat/Sidebar";
import { ChatArea } from "@/components/chat/ChatArea";
import { useConversations, ChatMessage } from "@/lib/conversations";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function ChatInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const urlQuery = searchParams.get("q") || undefined;

  // Guardar el query de la URL en un ref estable (no se pierde con re-renders ni router.replace)
  const initialQueryRef = useRef<string | undefined>(urlQuery);
  const [isLoading, setIsLoading] = useState(false);

  const {
    conversations,
    activeConvId,
    activeMessages,
    createConversation,
    addMessage,
    updateMessage,
    selectConversation,
    newConversation,
    deleteConversation,
    setActiveConvId,
  } = useConversations();

  // Limpiar ?q= de la URL al montar para que recargas no re-disparen el prompt
  useEffect(() => {
    if (urlQuery) {
      router.replace("/chat", { scroll: false });
    }
    // Solo al montar
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleNewConversation = useCallback(() => {
    // Al crear una nueva conversación, limpiar el query inicial
    initialQueryRef.current = undefined;
    newConversation();
    router.replace("/chat", { scroll: false });
  }, [newConversation, router]);

  /**
   * Punto de entrada para enviar un mensaje.
   * Crea la conversación si es la primera vez, luego llama al backend.
   */
  const handleSendMessage = async (text: string, history: ChatMessage[]) => {
    if (isLoading) return;

    // Crear conversación si no hay una activa
    let convId = activeConvId;
    if (!convId) {
      convId = createConversation(text);
      setActiveConvId(convId);
    }

    // Agregar mensaje del usuario
    const userMsg: ChatMessage = {
      id: `msg-${Date.now()}`,
      role: "user",
      content: text,
      timestamp: new Date(),
    };
    addMessage(convId, userMsg);
    setIsLoading(true);

    try {
      const historyPayload = history.map((m) => ({
        role: m.role,
        content:
          m.content ||
          m.literaryCard?.respuesta_texto ||
          "",
      }));

      const res = await fetch(`${API_BASE_URL}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: text, history: historyPayload }),
      });

      if (!res.ok) {
        throw new Error(`Error del servidor: ${res.status}`);
      }

      const data = await res.json();

      const assistantMsgId = `msg-${Date.now() + 1}`;
      const assistantMsg: ChatMessage = {
        id: assistantMsgId,
        role: "assistant",
        content: data.respuesta_texto || "",
        literaryCard: data.metadata
          ? { respuesta_texto: data.respuesta_texto, metadata: data.metadata }
          : undefined,
        timestamp: new Date(),
        relatedQuestions: [],
        fuentes: data.fuentes || [],
        imagenes_relacionadas: Array.isArray(data.imagenes_relacionadas)
          ? data.imagenes_relacionadas
          : [],
        isLoadingRelated: true,  // spinner de preguntas
      };

      addMessage(convId, assistantMsg);

      // Segunda llamada: preguntas relacionadas generadas por LLM
      fetch(`${API_BASE_URL}/api/related-questions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query: text,
          answer: data.respuesta_texto || "",
        }),
      })
        .then((r) => r.json())
        .then((rq) => {
          updateMessage(convId, assistantMsgId, {
            relatedQuestions: rq.questions || [],
            isLoadingRelated: false,
          });
        })
        .catch(() => {
          // En caso de fallo, quitar el spinner sin mostrar preguntas
          updateMessage(convId, assistantMsgId, { isLoadingRelated: false });
        });

    } catch (error) {
      console.error("[Chat] Error al contactar el backend:", error);

      const isNetworkError =
        error instanceof TypeError && error.message.includes("fetch");

      const errorMsg: ChatMessage = {
        id: `msg-${Date.now() + 1}`,
        role: "assistant",
        content: isNetworkError
          ? "No pude conectarme al servidor. Verifica que el backend esté corriendo (uvicorn) y que Docker con Neo4j esté activo."
          : `Ocurrió un error al procesar tu consulta. Intenta de nuevo en un momento.`,
        timestamp: new Date(),
        isError: true,
      };

      addMessage(convId, errorMsg);
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="flex h-screen w-full" style={{ background: "var(--color-bg-primary)" }}>
      <Sidebar
        conversations={conversations}
        activeConvId={activeConvId}
        onSelectConv={selectConversation}
        onNewConv={handleNewConversation}
        onDeleteConv={deleteConversation}
      />

      <main className="flex-1 flex flex-col min-w-0" style={{ background: "var(--color-bg-primary)" }}>
        <ChatArea
          key={activeConvId ?? "new"}
          initialQuery={initialQueryRef.current}
          messages={activeMessages}
          onSendMessage={handleSendMessage}
          isLoading={isLoading}
        />
      </main>
    </div>
  );
}

export default function ChatPage() {
  return (
    <Suspense fallback={<div className="h-screen w-full flex items-center justify-center text-text-muted">Cargando LetraScopio...</div>}>
      <ChatInner />
    </Suspense>
  );
}
