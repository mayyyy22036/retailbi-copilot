"use client";

/**
 * Écran Copilote : historique de la session à gauche, conversation au centre (chaque réponse est un rapport),
 * suggestions, contexte des données et actions à droite. La logique réseau reste dans useChatStream (SSE réel).
 */

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import Link from "next/link";
import { ArrowUp, Info, Plus, Search, SlidersHorizontal, Sparkles, Square } from "lucide-react";

import { Report, UserQuestion } from "@/components/copilot/Report";
import { SourceDrawer } from "@/components/SourceDrawer";
import { useApp } from "@/context/AppContext";
import { cn } from "@/lib/cn";
import type { ChatMessage, ChunkCitation } from "@/lib/types";

const SUGGESTIONS = [
  "Quelles catégories ont généré le plus de chiffre d'affaires en 2019 ?",
  "Comment évoluent les ventes mois par mois sur 2019 ?",
  "Quelles couleurs progressent le plus ce dernier mois ?",
  "Comment définit-on le panier moyen dans ce projet ?",
  "Quels articles risquent une rupture de stock ?",
  "Prévois les ventes des 14 prochains jours",
];

interface Turn {
  question: ChatMessage;
  answer?: ChatMessage;
}

function toTurns(messages: ChatMessage[]): Turn[] {
  const turns: Turn[] = [];
  for (const m of messages) {
    if (m.role === "user") turns.push({ question: m });
    else {
      const last = turns[turns.length - 1];
      if (last && !last.answer) last.answer = m;
    }
  }
  return turns;
}

const hhmm = (ms?: number) => (ms ? new Date(ms).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" }) : "");

export function CopilotScreen() {
  const { chat, newSession, settings, pendingPrompt, setPendingPrompt } = useApp();
  const { messages, streamState, isBusy, selectedCitation, setSelectedCitation, sendMessage, stopGeneration, retryLast } = chat;
  const [input, setInput] = useState("");
  const [filter, setFilter] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const turns = useMemo(() => toTurns(messages), [messages]);
  const lastId = messages[messages.length - 1]?.id;
  const title = turns[0]?.question.content ?? "Nouvelle analyse";

  // Question venue de la recherche globale ou d'un bouton « Demander au Copilote ».
  useEffect(() => {
    if (!pendingPrompt || isBusy) return;
    setPendingPrompt(null);
    void sendMessage(pendingPrompt);
  }, [pendingPrompt, isBusy, sendMessage, setPendingPrompt]);

  useEffect(() => {
    // Défile la conversation seule (scrollIntoView ferait aussi défiler la page entière).
    const el = scrollRef.current;
    el?.scrollTo({ top: el.scrollHeight, behavior: isBusy ? "auto" : "smooth" });
  }, [messages, isBusy]);

  useEffect(() => {
    if (!isBusy) inputRef.current?.focus();
  }, [isBusy]);

  const openCitation = useCallback((c: ChunkCitation) => setSelectedCitation(c), [setSelectedCitation]);
  const closeDrawer = useCallback(() => setSelectedCitation(null), [setSelectedCitation]);
  const ask = useCallback(
    (q: string) => {
      if (isBusy || q.trim().length < 3) return;
      void sendMessage(q.trim());
    },
    [isBusy, sendMessage],
  );

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    if (input.trim().length < 3 || isBusy) return;
    ask(input);
    setInput("");
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  const history = turns.filter((t) => t.question.content.toLowerCase().includes(filter.trim().toLowerCase()));

  return (
    <div className="flex min-h-0 flex-1 flex-col lg:h-[calc(100vh-3.5rem)] lg:flex-none lg:flex-row">
      <aside aria-label="Historique de la session" className="flex flex-col gap-3.5 border-b border-line bg-[#0A0F1A] px-2.5 py-3.5 lg:w-[220px] lg:shrink-0 lg:border-b-0 lg:border-r">
        <button type="button" className="btn btn-primary justify-center" onClick={newSession} disabled={isBusy}>
          <Plus className="h-4 w-4" aria-hidden /> Nouvelle analyse
        </button>
        <label className="flex h-[30px] items-center gap-2 rounded-ctl border border-[#1E2A40] bg-panel px-2.5 text-mute focus-within:border-brand-ring">
          <Search className="h-3.5 w-3.5" aria-hidden />
          <input
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            aria-label="Rechercher dans l'historique"
            placeholder="Rechercher"
            className="min-w-0 flex-1 bg-transparent text-[12.5px] text-fg outline-none placeholder:text-mute"
          />
        </label>
        <div className="flex min-h-0 flex-col gap-0.5 overflow-y-auto">
          <p className="eyebrow px-2.5 py-1">Cette session</p>
          {history.length === 0 && <p className="px-2.5 text-xs text-mute">{turns.length === 0 ? "Aucune question pour l'instant." : "Aucun résultat."}</p>}
          {history.map((t) => (
            <a
              key={t.question.id}
              href={`#${t.question.id}`}
              className="flex flex-col gap-0.5 rounded-ctl px-2.5 py-2 text-[12.5px] text-fg-2 transition-colors hover:bg-hover hover:text-fg"
            >
              <span className="truncate">{t.question.content}</span>
              <span className="text-[11px] text-mute">
                {hhmm(t.question.createdAt)}
                {t.answer?.answerKind ? ` · ${t.answer.answerKind === "sql" ? "chiffres" : "documentation"}` : ""}
              </span>
            </a>
          ))}
        </div>
        <p className="mt-auto hidden px-2.5 text-[11px] leading-snug text-mute lg:block">
          L&apos;historique reste dans cet onglet ; « Nouvelle analyse » repart d&apos;une conversation vierge.
        </p>
      </aside>

      <section aria-label="Conversation" className="flex min-h-[70vh] min-w-0 flex-1 flex-col lg:min-h-0">
        <div className="flex items-center justify-between gap-3 border-b border-line-soft px-7 py-3">
          <div className="flex min-w-0 items-center gap-2.5">
            <h1 className="truncate text-[15px] font-semibold text-fg">{title}</h1>
            {turns.length > 0 && (
              <span className="shrink-0 rounded-chip border border-line-strong px-1.5 py-0.5 text-[11px] text-fg-3">
                {turns.length} question{turns.length > 1 ? "s" : ""}
              </span>
            )}
          </div>
        </div>

        <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto" aria-live="polite" aria-busy={isBusy}>
          <div className="mx-auto flex w-full max-w-[980px] flex-col gap-6 px-7 pb-4 pt-6">
            {turns.length === 0 && (
              <div className="flex animate-rise flex-col items-center gap-5 py-14 text-center">
                <span className="flex h-12 w-12 items-center justify-center rounded-panel border border-ai-line bg-ai-bg">
                  <Sparkles className="h-6 w-6 text-ai-fg" aria-hidden />
                </span>
                <div className="flex flex-col gap-1.5">
                  <h2 className="text-lg font-semibold text-fg">Que voulez-vous analyser ?</h2>
                  <p className="max-w-md text-[13px] leading-relaxed text-fg-3">
                    Posez une question en français. Le copilote cherche dans la documentation, interroge la base de ventes en lecture seule et
                    répond par un rapport sourcé : synthèse, chiffres clés, graphique, tableau et requête.
                  </p>
                </div>
                <div className="grid w-full max-w-2xl gap-2 sm:grid-cols-2">
                  {SUGGESTIONS.slice(0, 4).map((q) => (
                    <button
                      key={q}
                      type="button"
                      onClick={() => ask(q)}
                      className="rounded-panel border border-line bg-panel px-4 py-3 text-left text-[13px] text-fg-2 transition-colors hover:border-line-hover hover:bg-hover hover:text-fg"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {turns.map((t) => (
              <div key={t.question.id} id={t.question.id} className="flex scroll-mt-4 flex-col gap-5">
                <UserQuestion text={t.question.content} />
                {t.answer && (
                  <Report
                    message={t.answer}
                    isActive={isBusy && t.answer.id === lastId}
                    streamState={streamState}
                    showTechnical={settings.showTechnical}
                    onOpenCitation={openCitation}
                    onRetry={t.answer.id === lastId && !isBusy ? retryLast : undefined}
                    onFollowUp={t.answer.id === lastId && !isBusy ? ask : undefined}
                  />
                )}
              </div>
            ))}
          </div>
        </div>

        <div className="border-t border-line-soft px-7 py-4">
          <form onSubmit={submit} className="mx-auto flex max-w-[980px] items-end gap-2 rounded-panel border border-line-strong bg-panel p-2 focus-within:border-brand-ring">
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
              placeholder="Posez une question sur les ventes, les produits, les clients…"
              className="max-h-40 min-h-[40px] flex-1 resize-none bg-transparent px-2 py-2.5 text-sm text-fg outline-none placeholder:text-mute disabled:opacity-60"
            />
            {isBusy ? (
              <button type="button" onClick={stopGeneration} className="btn h-9 border-bad-line bg-bad-bg text-bad-fg hover:bg-bad-bg">
                <Square className="h-3.5 w-3.5 fill-current" aria-hidden /> Arrêter
              </button>
            ) : (
              <button type="submit" disabled={input.trim().length < 3} className="btn btn-primary h-9 w-9 justify-center px-0" aria-label="Envoyer">
                <ArrowUp className="h-4 w-4" aria-hidden />
              </button>
            )}
          </form>
          <p className="mx-auto mt-2 max-w-[980px] text-[11px] text-mute">Entrée pour envoyer, Maj+Entrée pour aller à la ligne. Chaque chiffre renvoie à sa requête.</p>
        </div>
      </section>

      <aside aria-label="Contexte" className="flex flex-col gap-5 border-t border-line bg-[#0A0F1A] px-4 py-4 lg:w-[244px] lg:shrink-0 lg:overflow-y-auto lg:border-l lg:border-t-0">
        <div className="flex flex-col gap-2">
          <p className="eyebrow">Suggestions</p>
          {SUGGESTIONS.map((q) => (
            <button
              key={q}
              type="button"
              disabled={isBusy}
              onClick={() => ask(q)}
              className="rounded-ctl border border-line px-3 py-2 text-left text-[12.5px] leading-snug text-fg-2 transition-colors hover:border-line-hover hover:bg-hover hover:text-fg disabled:opacity-50"
            >
              {q}
            </button>
          ))}
        </div>
        <div className="flex flex-col gap-2">
          <p className="eyebrow">Contexte des données</p>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-xs">
            <dt className="text-mute">Période</dt>
            <dd className="text-right text-fg-2">sept. 2018 – sept. 2020</dd>
            <dt className="text-mute">Clients</dt>
            <dd className="text-right text-fg-2">échantillon de 5 %</dd>
            <dt className="text-mute">Prix</dt>
            <dd className="text-right text-fg-2">indice, pas en euros</dd>
            <dt className="text-mute">Canaux</dt>
            <dd className="text-right text-fg-2">canal 1 et canal 2</dd>
            <dt className="text-mute">Stock</dt>
            <dd className="text-right text-fg-2">simulé</dd>
          </dl>
          <p className={cn("flex gap-1.5 text-[11px] leading-snug text-mute")}>
            <Info className="mt-0.5 h-3 w-3 shrink-0" aria-hidden />
            Jeu de données H&amp;M (Kaggle). Pas de marge ni de retours dans les données.
          </p>
        </div>
        <div className="flex flex-col gap-2">
          <p className="eyebrow">Actions</p>
          <Link href="/rag-studio" className="btn btn-ghost justify-start">
            <Sparkles className="h-3.5 w-3.5" aria-hidden /> Inspecter la dernière réponse
          </Link>
          <Link href="/reglages" className="btn btn-ghost justify-start">
            <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden /> Réglages du copilote
          </Link>
        </div>
      </aside>

      <SourceDrawer citation={selectedCitation} onClose={closeDrawer} />
    </div>
  );
}
