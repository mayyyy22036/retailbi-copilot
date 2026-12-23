"use client";

/**
 * Custom Hook : consommation SSE résiliente (POST + JSON) avec @microsoft/fetch-event-source.
 *
 * - AbortController : le bouton Stop coupe la connexion HTTP ; l'API voit la déconnexion et arrête le LLM.
 * - Buffer de tokens (useRef) + requestAnimationFrame : au plus un rendu React par image (~60/s), quel que
 *   soit le débit du LLM, au lieu d'un setState par token.
 * - TTFT et latence mesurés dans le navigateur (ce que voit l'utilisatrice), en plus des timings de l'API.
 * - openWhenHidden : sans lui, la librairie ferme le flux quand l'onglet passe en arrière-plan puis RENVOIE
 *   la requête POST au retour (question posée deux fois, quota LLM consommé deux fois).
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { EventStreamContentType, fetchEventSource } from "@microsoft/fetch-event-source";

import { CHAT_STREAM_URL } from "@/lib/config";
import { parsePacket } from "@/lib/sse";
import type { ChatMessage, ChunkCitation, ServerPacket, StreamState, Telemetry } from "@/lib/types";

class FatalStreamError extends Error {
  override name = "FatalStreamError";
}

let idCounter = 0;
const newId = (prefix: string): string => `${prefix}-${Date.now()}-${++idCounter}`;

async function describeHttpError(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (typeof body === "object" && body !== null && "detail" in body) {
      const detail = (body as { detail: unknown }).detail;
      if (typeof detail === "string") return `HTTP ${response.status} : ${detail}`;
      if (Array.isArray(detail)) {
        const first: unknown = detail[0];
        if (typeof first === "object" && first !== null && "msg" in first) {
          return `HTTP ${response.status} : ${String((first as { msg: unknown }).msg)}`;
        }
      }
    }
  } catch {
    /* corps non JSON */
  }
  return `HTTP ${response.status} ${response.statusText}`.trim();
}

export interface UseChatStream {
  messages: ChatMessage[];
  streamState: StreamState;
  isBusy: boolean;
  selectedCitation: ChunkCitation | null;
  setSelectedCitation: (citation: ChunkCitation | null) => void;
  sendMessage: (prompt: string) => Promise<void>;
  stopGeneration: () => void;
  retryLast: () => void;
  clear: () => void;
}

export function useChatStream(
  endpoint: string = CHAT_STREAM_URL,
  sessionId: string = "default-session",
  topK: number = 5,
): UseChatStream {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [streamState, setStreamState] = useState<StreamState>({ status: "idle", statusMessage: "" });
  const [selectedCitation, setSelectedCitation] = useState<ChunkCitation | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const activeIdRef = useRef<string | null>(null);
  const bufferRef = useRef("");
  const rafRef = useRef<number | null>(null);
  const startRef = useRef(0);
  const tokenCountRef = useRef(0);
  const lastPromptRef = useRef<string | null>(null);

  const patchMessage = useCallback((id: string, patch: (m: ChatMessage) => ChatMessage) => {
    setMessages((prev) => prev.map((m) => (m.id === id ? patch(m) : m)));
  }, []);

  const patchTelemetry = useCallback(
    (id: string, extra: Partial<Telemetry>) =>
      patchMessage(id, (m) => ({
        ...m,
        telemetry: { tokenCount: tokenCountRef.current, ...m.telemetry, ...extra },
      })),
    [patchMessage],
  );

  /** Vide le buffer de tokens dans l'état React (un seul setState pour N tokens). */
  const flush = useCallback(() => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    const id = activeIdRef.current;
    const pending = bufferRef.current;
    if (!id || pending.length === 0) return;
    bufferRef.current = "";
    patchMessage(id, (m) => ({ ...m, content: m.content + pending }));
  }, [patchMessage]);

  const scheduleFlush = useCallback(() => {
    if (rafRef.current === null) {
      rafRef.current = requestAnimationFrame(() => {
        rafRef.current = null;
        flush();
      });
    }
  }, [flush]);

  const elapsed = () => Math.round(performance.now() - startRef.current);

  const stopGeneration = useCallback(() => {
    const controller = abortRef.current;
    const id = activeIdRef.current;
    if (!controller || !id) return;
    abortRef.current = null;
    controller.abort(); // ferme la connexion TCP : l'API détecte la déconnexion et arrête la génération
    flush();
    patchMessage(id, (m) => ({ ...m, status: "stopped" }));
    patchTelemetry(id, { clientTotalMs: elapsed(), tokenCount: tokenCountRef.current });
    activeIdRef.current = null;
    setStreamState({ status: "stopped", statusMessage: "Génération interrompue par l'utilisatrice." });
  }, [flush, patchMessage, patchTelemetry]);

  const sendMessage = useCallback(
    async (rawPrompt: string) => {
      const prompt = rawPrompt.trim();
      if (!prompt || abortRef.current) return;
      lastPromptRef.current = prompt;

      const assistantId = newId("asst");
      setMessages((prev) => [
        ...prev,
        { id: newId("user"), role: "user", content: prompt, createdAt: Date.now() },
        {
          id: assistantId,
          role: "assistant",
          content: "",
          status: "streaming",
          citations: [],
          telemetry: { tokenCount: 0 },
          createdAt: Date.now(),
        },
      ]);
      setStreamState({ status: "searching", statusMessage: "Connexion à l'API..." });

      const controller = new AbortController();
      abortRef.current = controller;
      activeIdRef.current = assistantId;
      bufferRef.current = "";
      tokenCountRef.current = 0;
      startRef.current = performance.now();
      let finished = false;

      const handle = (packet: ServerPacket) => {
        switch (packet.type) {
          case "status":
            setStreamState({ status: packet.step, statusMessage: packet.message });
            break;
          case "sources":
            patchMessage(assistantId, (m) => ({ ...m, citations: packet.citations }));
            if (packet.timings) patchTelemetry(assistantId, { retrievalTimings: packet.timings });
            break;
          case "sql":
            patchMessage(assistantId, (m) => ({
              ...m,
              sqlResult: { sql: packet.sql, tables: packet.tables, columns: [], rows: [], rowCount: 0, synthetic: false },
            }));
            break;
          case "rows":
            patchMessage(assistantId, (m) => ({
              ...m,
              sqlResult: {
                sql: m.sqlResult?.sql ?? "",
                tables: m.sqlResult?.tables ?? [],
                columns: packet.columns,
                rows: packet.rows,
                rowCount: packet.row_count,
                synthetic: packet.synthetic,
                labels: packet.labels ?? {},
                truncated: packet.truncated ?? false,
              },
            }));
            break;
          case "token":
            tokenCountRef.current += 1;
            if (tokenCountRef.current === 1) {
              patchTelemetry(assistantId, { clientTtftMs: elapsed() });
              setStreamState({ status: "streaming", statusMessage: "Génération en cours..." });
            }
            bufferRef.current += packet.content;
            scheduleFlush();
            break;
          case "done":
            finished = true;
            flush();
            patchMessage(assistantId, (m) => ({ ...m, status: "done", answerKind: packet.answer_kind }));
            patchTelemetry(assistantId, {
              clientTotalMs: elapsed(),
              serverTtftMs: packet.ttft_ms,
              serverTotalMs: packet.total_latency_ms,
              stageTimings: packet.timings,
              averageConfidence: packet.average_confidence,
              tokenCount: tokenCountRef.current,
              ...(packet.cache ? { cache: packet.cache } : {}),
              ...(packet.usage ? { usage: packet.usage } : {}),
              ...(packet.trace_id ? { traceId: packet.trace_id } : {}),
            });
            setStreamState({ status: "done", statusMessage: "Réponse terminée." });
            break;
          case "error":
            finished = true;
            flush();
            patchMessage(assistantId, (m) => ({ ...m, status: "error", errorMessage: `[${packet.stage}] ${packet.message}` }));
            patchTelemetry(assistantId, { clientTotalMs: elapsed() });
            setStreamState({ status: "error", statusMessage: packet.message });
            break;
        }
      };

      try {
        await fetchEventSource(endpoint, {
          method: "POST",
          // X-Session-Id : en Kubernetes, l'Ingress envoie toutes les questions d'une conversation au même pod
          // (mémoire des relances gardée dans le processus de l'API).
          headers: { "Content-Type": "application/json", Accept: EventStreamContentType, "X-Session-Id": sessionId },
          body: JSON.stringify({ prompt, session_id: sessionId, top_k: topK }),
          signal: controller.signal,
          openWhenHidden: true,
          async onopen(response) {
            const type = response.headers.get("content-type") ?? "";
            if (response.ok && type.startsWith(EventStreamContentType)) return;
            throw new FatalStreamError(await describeHttpError(response));
          },
          onmessage(event) {
            if (!event.data) return; // ping de sse-starlette
            const packet = parsePacket(event.data);
            if (packet) handle(packet);
          },
          onclose() {
            if (!finished) throw new FatalStreamError("Le serveur a fermé la connexion avant la fin de la réponse.");
          },
          onerror(err: unknown) {
            throw err; // pas de reconnexion automatique : on ne renvoie jamais une question au LLM sans le dire
          },
        });
      } catch (err: unknown) {
        if (!controller.signal.aborted) {
          const message =
            err instanceof FatalStreamError
              ? err.message
              : err instanceof TypeError
                ? "API injoignable : vérifiez que uvicorn tourne sur le port 8000 (et CORS_ORIGINS)."
                : err instanceof Error
                  ? err.message
                  : "Erreur inconnue.";
          flush();
          patchMessage(assistantId, (m) => ({ ...m, status: "error", errorMessage: message }));
          patchTelemetry(assistantId, { clientTotalMs: elapsed() });
          setStreamState({ status: "error", statusMessage: message });
        }
      } finally {
        if (abortRef.current === controller) abortRef.current = null;
        if (activeIdRef.current === assistantId) activeIdRef.current = null;
      }
    },
    [endpoint, sessionId, topK, flush, scheduleFlush, patchMessage, patchTelemetry],
  );

  const retryLast = useCallback(() => {
    if (lastPromptRef.current) void sendMessage(lastPromptRef.current);
  }, [sendMessage]);

  const clear = useCallback(() => {
    if (abortRef.current) return;
    setMessages([]);
    setSelectedCitation(null);
    setStreamState({ status: "idle", statusMessage: "" });
  }, []);

  // Fermeture de la page : on coupe le flux en cours.
  useEffect(
    () => () => {
      abortRef.current?.abort();
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    },
    [],
  );

  const isBusy = ["searching", "reranking", "sql", "generating", "streaming"].includes(streamState.status);

  return {
    messages,
    streamState,
    isBusy,
    selectedCitation,
    setSelectedCitation,
    sendMessage,
    stopGeneration,
    retryLast,
    clear,
  };
}
