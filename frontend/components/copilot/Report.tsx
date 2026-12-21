"use client";

/**
 * Réponse du Copilote présentée comme un rapport d'analyse : synthèse (texte du modèle avec ses sources),
 * points clés calculés sur le résultat, graphique, tableau, requête SQL repliable, sources avec leur pertinence,
 * détail de l'exécution (temps par étape, cache, jetons) et relances. Tout vient du flux SSE réel.
 */

import { memo, useMemo, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  Copy,
  Database,
  Download,
  Loader2,
  OctagonX,
  RotateCcw,
  Sparkles,
  Zap,
} from "lucide-react";

import { averageConfidence, citedIndexes, confidenceLevel } from "@/lib/citations";
import { cn } from "@/lib/cn";
import { STAGE_LABELS, fmtInt, fmtMs, fmtPercent, fmtSeconds } from "@/lib/format";
import { deriveFindings, downloadText, suggestFollowUps, toCsv } from "@/lib/report";
import type { ChatMessage, ChunkCitation, StreamState } from "@/lib/types";

import { AnswerText } from "../AnswerText";
import { LEVEL } from "../SourceDrawer";
import { SqlChart } from "../SqlChart";
import { ResultTable, SqlCode } from "../SqlResultPanel";
import { Chip } from "../ui/primitives";

const STEPS: { key: string; label: string }[] = [
  { key: "searching", label: "Recherche dans les documents" },
  { key: "reranking", label: "Tri des passages par pertinence" },
  { key: "sql", label: "Écriture et exécution de la requête" },
  { key: "generating", label: "Rédaction de la synthèse" },
];

function Progress({ state }: { state: StreamState }) {
  const current = STEPS.findIndex((s) => s.key === state.status);
  return (
    <ol role="status" aria-live="polite" className="flex flex-col gap-2 text-[13px]">
      {STEPS.map((s, i) => {
        const done = current > i;
        const active = current === i || (current === -1 && i === 0);
        return (
          <li key={s.key} className={cn("flex items-center gap-2.5", done ? "text-fg-3" : active ? "text-fg" : "text-mute/60")}>
            <span className="flex h-4 w-4 items-center justify-center">
              {done ? (
                <Check className="h-3.5 w-3.5 text-ok-fg" aria-hidden />
              ) : active ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-ai" aria-hidden />
              ) : (
                <span className="h-1.5 w-1.5 rounded-full bg-line-hover" aria-hidden />
              )}
            </span>
            {s.label}
            {active && state.statusMessage && <span className="truncate text-xs text-mute">· {state.statusMessage}</span>}
          </li>
        );
      })}
    </ol>
  );
}

function Section({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn("border-b border-line-soft px-5 py-4 last:border-b-0", className)}>{children}</div>;
}

function Collapsible({ title, meta, open, children }: { title: string; meta?: React.ReactNode; open?: boolean; children: React.ReactNode }) {
  return (
    <details open={open} className="group border-b border-line-soft last:border-b-0">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-5 py-3 text-[13px] font-medium text-fg-2 hover:bg-hover/60">
        <ChevronDown className="h-3.5 w-3.5 text-mute transition group-open:rotate-180" aria-hidden />
        {title}
        {meta && <span className="ml-auto text-xs font-normal text-mute">{meta}</span>}
      </summary>
      <div className="px-5 pb-4">{children}</div>
    </details>
  );
}

function SourceRow({ citation, cited, onOpen }: { citation: ChunkCitation; cited: boolean; onOpen: (c: ChunkCitation) => void }) {
  const meta = citation.metadata;
  const isSql = meta.kind === "sql";
  const level = citation.score !== null ? LEVEL[confidenceLevel(citation.score)] : null;
  return (
    <li>
      <button
        type="button"
        onClick={() => onOpen(citation)}
        className={cn(
          "grid w-full grid-cols-[22px_1fr_auto] items-center gap-3 rounded-ctl px-2 py-2 text-left transition-colors hover:bg-hover",
          !cited && !isSql && "opacity-70",
        )}
      >
        <span className={cn("flex h-[22px] w-[22px] items-center justify-center rounded-chip text-[11px] font-semibold", isSql ? "bg-cyan-bg text-cyan-fg" : "bg-ai-bg text-ai-fg")}>
          {isSql ? <Database className="h-3 w-3" aria-hidden /> : citation.index}
        </span>
        <span className="min-w-0">
          <span className="block truncate text-[13px] text-fg">{isSql ? "Requête sur la base de ventes" : citation.document_id}</span>
          <span className="block truncate text-xs text-mute">
            {isSql
              ? `${fmtInt(meta.row_count)} ligne(s) · ${meta.tables.length} table(s)`
              : [meta.section, cited ? "citée dans la synthèse" : "fournie au modèle, non citée"].filter(Boolean).join(" · ")}
          </span>
        </span>
        {level && citation.score !== null ? (
          <span className="flex items-center gap-2">
            <span className="hidden h-1.5 w-16 overflow-hidden rounded-full bg-[#141D30] sm:block" aria-hidden>
              <span className={cn("block h-full rounded-full", level.bar)} style={{ width: `${Math.max(4, citation.score * 100)}%` }} />
            </span>
            <span className="num w-10 text-right text-xs text-fg-2">{fmtPercent(citation.score)}</span>
          </span>
        ) : (
          <span aria-hidden />
        )}
      </button>
    </li>
  );
}

interface ReportProps {
  message: ChatMessage;
  isActive: boolean;
  streamState: StreamState;
  showTechnical: boolean;
  onOpenCitation: (citation: ChunkCitation) => void;
  onRetry?: () => void;
  onFollowUp?: (prompt: string) => void;
}

export const Report = memo(function Report({ message, isActive, streamState, showTechnical, onOpenCitation, onRetry, onFollowUp }: ReportProps) {
  const [copied, setCopied] = useState(false);
  const citations = useMemo(() => message.citations ?? [], [message.citations]);
  const cited = useMemo(() => citedIndexes(message.content), [message.content]);
  const docSources = citations.filter((c) => c.metadata.kind === "document");
  const sqlSource = citations.find((c) => c.metadata.kind === "sql");
  const result = message.sqlResult;
  const findings = useMemo(() => (result && message.status === "done" ? deriveFindings(result) : []), [result, message.status]);
  const followUps = useMemo(() => suggestFollowUps(message), [message]);
  const t = message.telemetry;
  const confidence = message.status === "done" ? averageConfidence(message.content, citations) : null;
  const level = confidence !== null ? LEVEL[confidenceLevel(confidence)] : null;
  const waiting = isActive && message.content.length === 0;
  const timings = t ? Object.entries({ ...t.retrievalTimings, ...t.stageTimings }).filter(([k, v]) => STAGE_LABELS[k] && v > 0) : [];
  const maxTiming = Math.max(1, ...timings.map(([, v]) => v));

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(message.content.replace(/\[\d{1,2}\]/g, ""));
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };

  const facts = [
    t?.clientTotalMs !== undefined ? fmtSeconds(t.clientTotalMs) : null,
    result ? `${fmtInt(result.rowCount)} ligne(s) de données` : null,
    docSources.length > 0 ? `${docSources.length} document(s)` : null,
  ].filter(Boolean);

  return (
    <article aria-label="Rapport d'analyse" className="flex animate-rise items-start gap-3">
      <span aria-hidden className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] border border-ai-line bg-ai-bg">
        <Sparkles className="h-[15px] w-[15px] text-ai-fg" />
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2 text-xs text-fg-3">
          <b className="text-[13px] font-semibold text-fg">Rapport d&apos;analyse</b>
          {facts.map((f) => (
            <span key={f} className="num">
              · {f}
            </span>
          ))}
          <span className="ml-auto flex flex-wrap items-center gap-1.5">
            {t?.cache?.hit && (
              <Chip tone="cyan" title={t.cache.matchedQuestion ? `Question d'origine : ${t.cache.matchedQuestion}` : undefined}>
                <Zap className="h-3 w-3" aria-hidden />
                Réponse du cache
                {t.cache.kind === "semantic" && typeof t.cache.similarity === "number" ? ` · similarité ${fmtPercent(t.cache.similarity)}` : ""}
              </Chip>
            )}
            {level && confidence !== null && (
              <Chip tone={level.tone} title="Moyenne des scores de pertinence des sources citées">
                Confiance {level.label.toLowerCase()} · {fmtPercent(confidence)}
              </Chip>
            )}
          </span>
        </div>

        <div className={cn("overflow-hidden rounded-panel border bg-panel", message.status === "error" ? "border-bad-line" : "border-line")}>
          <Section className="flex flex-col gap-3 px-5 py-[18px]">
            <p className="eyebrow !text-ai">Synthèse</p>
            {waiting ? (
              <Progress state={streamState} />
            ) : (
              <AnswerText
                text={message.content}
                citations={citations}
                onOpenCitation={onOpenCitation}
                showCursor={isActive}
                trailingCitation={message.answerKind === "sql" ? sqlSource : undefined}
              />
            )}
            {result?.synthetic && (
              <p className="flex items-start gap-2 text-[13px] leading-snug text-warn-fg">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
                Les niveaux de stock sont simulés (le jeu de données ne contient pas de stock réel) : à lire comme un exercice.
              </p>
            )}
            {result?.truncated && (
              <p className="flex items-start gap-2 text-[13px] leading-snug text-warn-fg">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
                Le résultat a atteint la limite de lignes : les chiffres ci-dessous ne couvrent peut-être pas tout.
              </p>
            )}
            {message.status === "stopped" && (
              <p className="inline-flex items-center gap-1.5 text-xs text-mute">
                <OctagonX className="h-3.5 w-3.5" aria-hidden /> Génération interrompue.
              </p>
            )}
            {message.status === "error" && (
              <div role="alert" className="flex flex-wrap items-center gap-2 rounded-ctl border border-bad-line bg-bad-bg px-3 py-2 text-xs text-bad-fg">
                <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden />
                <span className="flex-1">{message.errorMessage}</span>
                {onRetry && (
                  <button type="button" onClick={onRetry} className="btn h-7 text-xs">
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden /> Réessayer
                  </button>
                )}
              </div>
            )}
          </Section>

          {findings.length > 0 && (
            <div className="grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] border-b border-line-soft">
              {findings.map((f) => (
                <div key={f.text} className="-mr-px flex min-w-0 flex-col gap-1 border-r border-line-soft px-5 py-3.5">
                  <span className="num truncate text-[19px] font-semibold tracking-[-0.01em] text-fg" title={f.value}>
                    {f.value}
                  </span>
                  <span className="text-[12.5px] leading-snug text-fg-3">{f.text}</span>
                </div>
              ))}
            </div>
          )}

          {result && result.columns.length > 0 && result.rows.length > 0 && (
            <>
              <Section>
                <SqlChart columns={result.columns} rows={result.rows} synthetic={result.synthetic} labels={result.labels} />
              </Section>
              <div className="border-b border-line-soft">
                <div className="flex items-center justify-between px-5 pb-1 pt-3">
                  <p className="eyebrow">Données</p>
                  <button
                    type="button"
                    className="btn btn-ghost h-7 text-xs"
                    onClick={() => downloadText(toCsv(result), "retail-intelligence-resultat.csv")}
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden /> Exporter en CSV
                  </button>
                </div>
                <ResultTable columns={result.columns} rows={result.rows} labels={result.labels} maxRows={8} />
              </div>
              <Collapsible title="Requête SQL exécutée" meta="lecture seule, validée" open={showTechnical}>
                <SqlCode sql={result.sql} />
              </Collapsible>
            </>
          )}

          {(docSources.length > 0 || sqlSource) && (
            <Collapsible title="Sources" meta={`${docSources.length + (sqlSource ? 1 : 0)} au total`} open={showTechnical || docSources.length > 0}>
              <ul className="flex flex-col">
                {sqlSource && <SourceRow citation={sqlSource} cited onOpen={onOpenCitation} />}
                {docSources.map((c) => (
                  <SourceRow key={c.chunk_id + c.index} citation={c} cited={cited.has(c.index)} onOpen={onOpenCitation} />
                ))}
              </ul>
            </Collapsible>
          )}

          {t && message.status !== "streaming" && (t.clientTotalMs !== undefined || timings.length > 0) && (
            <Collapsible title="Exécution" meta={t.clientTtftMs !== undefined ? `1er mot en ${fmtMs(t.clientTtftMs)}` : undefined} open={showTechnical}>
              <div className="grid gap-4 md:grid-cols-[1fr_220px]">
                <ul className="flex flex-col gap-1.5" aria-label="Temps par étape">
                  {timings.length === 0 && <li className="text-xs text-mute">Aucune étape chronométrée (réponse du cache).</li>}
                  {timings.map(([k, v]) => (
                    <li key={k} className="grid grid-cols-[minmax(0,1fr)_90px_64px] items-center gap-3 text-xs">
                      <span className="truncate text-fg-3">{STAGE_LABELS[k]}</span>
                      <span className="h-1.5 overflow-hidden rounded-full bg-[#141D30]" aria-hidden>
                        <span className="block h-full rounded-full bg-s1" style={{ width: `${Math.max(3, (v / maxTiming) * 100)}%` }} />
                      </span>
                      <span className="num text-right text-fg-2">{fmtMs(v)}</span>
                    </li>
                  ))}
                </ul>
                <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                  <dt className="text-mute">Premier mot</dt>
                  <dd className="num text-right text-fg">{fmtMs(t.clientTtftMs)}</dd>
                  <dt className="text-mute">Total</dt>
                  <dd className="num text-right text-fg">{fmtMs(t.clientTotalMs)}</dd>
                  {t.usage && (
                    <>
                      <dt className="text-mute">Jetons{t.usage.estimated ? " (estimés)" : ""}</dt>
                      <dd className="num text-right text-fg">
                        {fmtInt(t.usage.inputTokens)} + {fmtInt(t.usage.outputTokens)}
                      </dd>
                      {t.usage.model && (
                        <>
                          <dt className="text-mute">Modèle</dt>
                          <dd className="truncate text-right text-fg-2">{t.usage.model}</dd>
                        </>
                      )}
                    </>
                  )}
                  {t.traceId && (
                    <>
                      <dt className="text-mute">Trace</dt>
                      <dd className="text-right">
                        <Link href={`/rag-studio?trace=${encodeURIComponent(t.traceId)}`} className="font-mono text-brand-fg hover:underline">
                          {t.traceId.slice(0, 8)}
                        </Link>
                      </dd>
                    </>
                  )}
                </dl>
              </div>
            </Collapsible>
          )}
        </div>

        {message.status !== "streaming" && message.content && (
          <div className="flex flex-wrap items-center gap-2">
            {onFollowUp &&
              followUps.map((q) => (
                <button key={q} type="button" onClick={() => onFollowUp(q)} className="btn h-7 rounded-full px-3 text-xs text-fg-2">
                  {q}
                </button>
              ))}
            <span className="ml-auto flex gap-1">
              <button type="button" className="icon-btn h-7 w-7" onClick={() => void copy()} aria-label="Copier la synthèse" title="Copier la synthèse">
                {copied ? <Check className="h-3.5 w-3.5" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />}
              </button>
              {onRetry && (
                <button type="button" className="icon-btn h-7 w-7" onClick={onRetry} aria-label="Relancer la question" title="Relancer la question">
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden />
                </button>
              )}
            </span>
          </div>
        )}
      </div>
    </article>
  );
});

export function UserQuestion({ text, initial = "R" }: { text: string; initial?: string }) {
  return (
    <div className="flex animate-rise items-start justify-end gap-2.5">
      <div className="max-w-[560px] whitespace-pre-wrap rounded-[10px_10px_2px_10px] border border-[#22325A] bg-[#16213A] px-3.5 py-2.5 text-sm leading-normal text-fg">
        {text}
      </div>
      <span aria-hidden className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#1C2B52] text-[11.5px] font-semibold text-[#CFE0FF]">
        {initial}
      </span>
    </div>
  );
}
