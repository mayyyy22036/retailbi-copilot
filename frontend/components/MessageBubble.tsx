"use client";

import { memo } from "react";
import { AlertTriangle, ChevronDown, OctagonX, RotateCcw } from "lucide-react";

import { cn } from "@/lib/cn";
import { citedIndexes } from "@/lib/citations";
import { fmtMs } from "@/lib/format";
import type { ChatMessage, ChunkCitation } from "@/lib/types";

import { AnswerText } from "./AnswerText";
import { CitationBadge } from "./CitationBadge";
import { SqlChart } from "./SqlChart";
import { SqlResultPanel } from "./SqlResultPanel";

interface MessageBubbleProps {
  message: ChatMessage;
  isActive: boolean;
  onOpenCitation: (citation: ChunkCitation) => void;
  onRetry?: () => void;
}

/**
 * Une bulle de message. memo() : pendant le streaming, seules les props de la bulle active changent ;
 * les bulles précédentes (même objet message) ne sont pas re-rendues.
 */
export const MessageBubble = memo(function MessageBubble({ message, isActive, onOpenCitation, onRetry }: MessageBubbleProps) {
  if (message.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl bg-blue-600 px-5 py-3 text-sm text-white shadow-sm">{message.content}</div>
      </div>
    );
  }

  const citations = message.citations ?? [];
  const cited = citedIndexes(message.content);
  const docSources = citations.filter((c) => c.metadata.kind === "document");
  const sqlSource = citations.find((c) => c.metadata.kind === "sql");
  const t = message.telemetry;
  const waiting = isActive && message.content.length === 0;

  return (
    <div className="flex justify-start">
      <div
        className={cn(
          "w-full max-w-[85%] space-y-3 rounded-2xl border bg-white p-5 shadow-sm",
          message.status === "error" ? "border-rose-200" : "border-slate-200",
        )}
      >
        {waiting ? (
          <span aria-label="En attente du premier token" className="inline-block h-4 w-1.5 animate-pulse rounded-sm bg-blue-600 align-middle" />
        ) : (
          <AnswerText
            text={message.content}
            citations={citations}
            onOpenCitation={onOpenCitation}
            showCursor={isActive}
            trailingCitation={message.answerKind === "sql" ? sqlSource : undefined}
          />
        )}

        {message.status === "stopped" && (
          <p className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-500">
            <OctagonX className="h-3.5 w-3.5" aria-hidden /> Génération interrompue (connexion fermée).
          </p>
        )}

        {message.status === "error" && (
          <div role="alert" className="flex flex-wrap items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden />
            <span className="flex-1">{message.errorMessage}</span>
            {onRetry && (
              <button
                type="button"
                onClick={onRetry}
                className="inline-flex items-center gap-1 rounded-md border border-rose-300 bg-white px-2 py-1 font-semibold hover:bg-rose-100"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden /> Réessayer
              </button>
            )}
          </div>
        )}

        {message.sqlResult && message.sqlResult.columns.length > 0 && (
          <SqlChart
            columns={message.sqlResult.columns}
            rows={message.sqlResult.rows}
            synthetic={message.sqlResult.synthetic}
            labels={message.sqlResult.labels}
          />
        )}

        {message.sqlResult && (
          <details className="group rounded-lg border border-indigo-100 bg-indigo-50/40 p-3">
            <summary className="flex cursor-pointer list-none items-center gap-1.5 text-xs font-semibold text-indigo-800">
              <ChevronDown className="h-3.5 w-3.5 transition group-open:rotate-180" aria-hidden />
              Requête SQL validée et résultat ({message.sqlResult.rowCount.toLocaleString("fr-FR")} ligne(s)
              {message.sqlResult.truncated ? ", tronqué" : ""})
            </summary>
            <div className="mt-2">
              <SqlResultPanel {...message.sqlResult} />
            </div>
          </details>
        )}

        {(docSources.length > 0 || sqlSource) && (
          <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
            <span className="text-xs font-semibold text-slate-500">Sources :</span>
            {sqlSource && <CitationBadge citation={sqlSource} onOpen={onOpenCitation} variant="list" />}
            {docSources.map((c) => (
              <span key={c.chunk_id + c.index} className={cn(!cited.has(c.index) && message.content && "opacity-60")}>
                <CitationBadge citation={c} onOpen={onOpenCitation} variant="list" />
              </span>
            ))}
          </div>
        )}

        {t && (t.clientTtftMs !== undefined || t.clientTotalMs !== undefined) && (
          <p className="flex flex-wrap gap-x-4 font-mono text-[11px] text-slate-500">
            <span>
              TTFT : <strong className="text-slate-700">{fmtMs(t.clientTtftMs)}</strong>
            </span>
            {t.clientTotalMs !== undefined && (
              <span>
                Total : <strong className="text-slate-700">{fmtMs(t.clientTotalMs)}</strong>
              </span>
            )}
            {message.answerKind && <span>Type : {message.answerKind === "sql" ? "chiffres (SQL)" : "documentation (RAG)"}</span>}
          </p>
        )}
      </div>
    </div>
  );
});
