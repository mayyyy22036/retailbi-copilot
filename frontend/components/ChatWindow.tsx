"use client";

/**
 * Fenêtre de chat : historique, streaming avec curseur, pastilles de citations, bouton Stop,
 * bandeau télémétrique et volet d'inspection des sources. La logique réseau est dans useChatStream.
 */

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Loader2, Send, Sparkles, Square, Trash2 } from "lucide-react";

import { useApiHealth } from "@/hooks/useApiHealth";
import { useChatStream } from "@/hooks/useChatStream";
import { averageConfidence } from "@/lib/citations";
import { cn } from "@/lib/cn";
import type { ChunkCitation } from "@/lib/types";

import { AnalyticsDashboard } from "./AnalyticsDashboard";
import { MessageBubble } from "./MessageBubble";
import { SourceDrawer } from "./SourceDrawer";

const EXAMPLES = [
  "Comment définit-on le panier moyen dans ce projet ?",
  "Quelles sont les 5 couleurs (colour_group_name) les plus vendues en unités sur toute la période ?",
  "Peut-on calculer la marge brute par couleur ?",
];

const HEALTH_STYLE = {
  checking: "bg-slate-400",
  ok: "bg-emerald-500",
  degraded: "bg-amber-500",
  down: "bg-rose-500",
} as const;

const HEALTH_LABEL = { checking: "API…", ok: "API prête", degraded: "API dégradée", down: "API injoignable" } as const;

export function ChatWindow() {
  const [input, setInput] = useState("");
  const { messages, streamState, isBusy, selectedCitation, setSelectedCitation, sendMessage, stopGeneration, retryLast, clear } =
    useChatStream();
  const health = useApiHealth();
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const lastAssistant = useMemo(() => [...messages].reverse().find((m) => m.role === "assistant"), [messages]);
  const lastId = messages[messages.length - 1]?.id;

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: isBusy ? "auto" : "smooth", block: "end" });
  }, [messages, isBusy]);

  useEffect(() => {
    if (!isBusy) inputRef.current?.focus();
  }, [isBusy]);

  const openCitation = useCallback((c: ChunkCitation) => setSelectedCitation(c), [setSelectedCitation]);
  const closeDrawer = useCallback(() => setSelectedCitation(null), [setSelectedCitation]);

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    if (!input.trim() || isBusy) return;
    void sendMessage(input);
    setInput("");
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) submit();
    if (e.key === "Enter" && !e.shiftKey) e.preventDefault();
  };

  const t = lastAssistant?.telemetry;
  const confidence = lastAssistant ? averageConfidence(lastAssistant.content, lastAssistant.citations ?? []) : null;
  const stageTimings = t ? { ...t.retrievalTimings, ...t.stageTimings } : undefined;

  return (
    <div className="flex h-screen flex-col">
      <header className="flex h-16 shrink-0 items-center justify-between border-b border-slate-200 bg-white px-4 shadow-sm sm:px-8">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-600 text-white shadow">
            <Sparkles className="h-5 w-5" aria-hidden />
          </div>
          <div>
            <h1 className="text-base font-bold">RetailBI-Copilot</h1>
            <p className="hidden text-xs font-medium text-slate-500 sm:block">
              RAG hybride Qdrant + BM25 · reranker Cross-Encoder · Text-to-SQL PostgreSQL · SSE
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <span
            title={health.detail}
            className="flex items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs font-semibold text-slate-600"
          >
            <span className={cn("h-2 w-2 rounded-full", HEALTH_STYLE[health.state], health.state === "ok" && "animate-pulse")} />
            {HEALTH_LABEL[health.state]}
          </span>
          <button
            type="button"
            onClick={clear}
            disabled={isBusy || messages.length === 0}
            title="Effacer la conversation"
            aria-label="Effacer la conversation"
            className="rounded-lg p-2 text-slate-500 transition hover:bg-slate-100 disabled:opacity-40"
          >
            <Trash2 className="h-4 w-4" />
          </button>
        </div>
      </header>

      {lastAssistant && (
        <div className="shrink-0 border-b border-slate-200 bg-slate-50 px-4 py-3">
          <div className="mx-auto max-w-5xl">
            <AnalyticsDashboard
              ttftMs={t?.clientTtftMs}
              totalLatencyMs={t?.clientTotalMs}
              tokenCount={t?.tokenCount ?? 0}
              averageConfidence={confidence}
              serverTtftMs={t?.serverTtftMs}
              stageTimings={stageTimings}
              stopped={lastAssistant.status === "stopped"}
              answerKind={lastAssistant.answerKind}
              calibrated={(lastAssistant.citations ?? []).some(
                (c) => c.metadata.kind === "document" && c.metadata.score_kind === "cross-encoder-calibre",
              )}
            />
          </div>
        </div>
      )}

      <main className="flex-1 overflow-y-auto px-4 py-6" aria-live="polite" aria-busy={isBusy}>
        <div className="mx-auto max-w-4xl space-y-5">
          {messages.length === 0 && (
            <div className="my-16 flex flex-col items-center text-center">
              <div className="rounded-2xl bg-blue-50 p-6 shadow-inner">
                <Sparkles className="mx-auto mb-2 h-10 w-10 text-blue-600" aria-hidden />
                <h2 className="text-lg font-bold">Posez une question métier</h2>
                <p className="mt-1 max-w-md text-xs leading-relaxed text-slate-500">
                  Le copilote cherche les définitions dans le corpus, écrit et exécute une requête SQL en lecture seule si
                  la question demande des chiffres, et cite ses sources : cliquez sur une pastille pour voir la preuve.
                </p>
              </div>
              <div className="mt-6 flex flex-col gap-2">
                {EXAMPLES.map((q) => (
                  <button
                    key={q}
                    type="button"
                    onClick={() => void sendMessage(q)}
                    className="rounded-xl border border-slate-200 bg-white px-4 py-2 text-left text-sm text-slate-700 shadow-sm transition hover:border-blue-300 hover:bg-blue-50"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m) => (
            <MessageBubble
              key={m.id}
              message={m}
              isActive={isBusy && m.id === lastId}
              onOpenCitation={openCitation}
              onRetry={m.status === "error" && m.id === lastId ? retryLast : undefined}
            />
          ))}

          {isBusy && streamState.status !== "streaming" && (
            <div role="status" className="flex w-fit items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-4 py-2 text-xs text-blue-700">
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
              <span>{streamState.statusMessage}</span>
            </div>
          )}
          <div ref={endRef} />
        </div>
      </main>

      <footer className="shrink-0 border-t border-slate-200 bg-white p-4">
        <form onSubmit={submit} className="mx-auto flex max-w-4xl items-end gap-3">
          <label htmlFor="prompt" className="sr-only">
            Votre question
          </label>
          <textarea
            id="prompt"
            ref={inputRef}
            rows={1}
            value={input}
            maxLength={500}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            disabled={isBusy}
            placeholder="Posez votre question (Entrée pour envoyer, Maj+Entrée pour aller à la ligne)…"
            className="max-h-40 min-h-[48px] flex-1 resize-y rounded-xl border border-slate-300 px-4 py-3 text-sm focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-100 disabled:bg-slate-100"
          />
          {isBusy ? (
            <button
              type="button"
              onClick={stopGeneration}
              className="inline-flex h-12 items-center gap-2 rounded-xl bg-rose-600 px-5 text-sm font-semibold text-white shadow-sm transition hover:bg-rose-700 focus:outline-none focus:ring-2 focus:ring-rose-400"
            >
              <Square className="h-4 w-4 fill-white" aria-hidden />
              Stop
            </button>
          ) : (
            <button
              type="submit"
              disabled={input.trim().length < 3}
              className="inline-flex h-12 items-center gap-2 rounded-xl bg-blue-600 px-5 text-sm font-semibold text-white shadow-sm transition hover:bg-blue-700 disabled:opacity-50"
            >
              <Send className="h-4 w-4" aria-hidden />
              Envoyer
            </button>
          )}
        </form>
      </footer>

      <SourceDrawer citation={selectedCitation} onClose={closeDrawer} />
    </div>
  );
}
