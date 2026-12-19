"use client";

/**
 * Volet latéral (slide-over) d'inspection d'une source : extrait exact envoyé au LLM, chunk retenu,
 * score Cross-Encoder normalisé, scores bruts de chaque étape ; pour le SQL : requête et résultat.
 */

import { useEffect, useRef, useState } from "react";
import { Check, CheckCircle2, Copy, Database, FileText, X } from "lucide-react";

import { cn } from "@/lib/cn";
import { confidenceLevel } from "@/lib/citations";
import { fmtPercent } from "@/lib/format";
import type { ChunkCitation } from "@/lib/types";

import { SqlChart } from "./SqlChart";
import { SqlResultPanel } from "./SqlResultPanel";

const LEVEL = {
  high: { label: "Élevée", bar: "bg-emerald-500", badge: "border-emerald-300 bg-emerald-100 text-emerald-800" },
  medium: { label: "Moyenne", bar: "bg-amber-500", badge: "border-amber-300 bg-amber-100 text-amber-800" },
  low: { label: "Faible", bar: "bg-rose-500", badge: "border-rose-300 bg-rose-100 text-rose-800" },
} as const;

const SCORE_NAMES: Record<string, string> = {
  cross: "Cross-Encoder brut (bge-reranker-base)",
  cosine: "Cosinus dense (bge-m3)",
  bm25: "BM25",
  rrf: "Fusion RRF",
};

interface SourceDrawerProps {
  citation: ChunkCitation | null;
  onClose: () => void;
}

function referenceText(c: ChunkCitation): string {
  if (c.metadata.kind === "sql") return `RetailBI-Copilot · requête SQL (lecture seule)\n${c.content_snippet}`;
  const section = c.metadata.section ? ` · section « ${c.metadata.section} »` : "";
  return `[${c.index}] ${c.document_id}${section} · chunk ${c.chunk_id} · score Cross-Encoder ${fmtPercent(c.score)}`;
}

export function SourceDrawer({ citation, onClose }: SourceDrawerProps) {
  const [copied, setCopied] = useState(false);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!citation) return;
    setCopied(false);
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [citation, onClose]);

  if (!citation) return null;

  const meta = citation.metadata;
  const isSql = meta.kind === "sql";
  const level = citation.score !== null ? LEVEL[confidenceLevel(citation.score)] : null;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(referenceText(citation));
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50" role="dialog" aria-modal="true" aria-labelledby="drawer-title">
      <button
        type="button"
        aria-label="Fermer le volet"
        onClick={onClose}
        className="absolute inset-0 h-full w-full cursor-default bg-slate-900/40 backdrop-blur-[2px]"
      />
      <aside className="absolute inset-y-0 right-0 flex w-full max-w-lg animate-slide-in flex-col bg-white shadow-2xl">
        <header className="flex items-center justify-between border-b border-slate-200 bg-slate-50 px-6 py-4">
          <div className="flex items-center gap-2">
            {isSql ? (
              <Database className="h-5 w-5 text-indigo-600" aria-hidden />
            ) : (
              <FileText className="h-5 w-5 text-blue-600" aria-hidden />
            )}
            <h2 id="drawer-title" className="text-base font-semibold">
              {isSql ? "Preuve chiffrée : requête exécutée" : `Preuve documentaire [${citation.index}]`}
            </h2>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Fermer"
            className="rounded-lg p-1.5 text-slate-500 transition hover:bg-slate-200 hover:text-slate-700 focus:outline-none focus:ring-2 focus:ring-blue-400"
          >
            <X className="h-5 w-5" />
          </button>
        </header>

        <div className="flex-1 space-y-6 overflow-y-auto p-6">
          {meta.kind === "document" && (
            <>
              <section className="space-y-3 rounded-xl border border-slate-200 p-4 shadow-sm">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium uppercase tracking-wider text-slate-500">
                    {meta.score_kind === "cosinus"
                      ? "Pertinence (cosinus, pas de reranker)"
                      : meta.score_kind === "cross-encoder-calibre"
                        ? "Pertinence Cross-Encoder (calibrée sur le golden)"
                        : "Pertinence Cross-Encoder (score brut)"}
                  </span>
                  {level && (
                    <span className={cn("inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-semibold", level.badge)}>
                      <CheckCircle2 className="h-3.5 w-3.5" aria-hidden />
                      {fmtPercent(citation.score)} · {level.label}
                    </span>
                  )}
                </div>
                {citation.score !== null && level && (
                  <div
                    className="h-2 w-full overflow-hidden rounded-full bg-slate-100"
                    role="meter"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={Math.round(citation.score * 100)}
                    aria-label="Score de pertinence"
                  >
                    <div className={cn("h-full rounded-full", level.bar)} style={{ width: `${Math.max(2, citation.score * 100)}%` }} />
                  </div>
                )}
                <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                  <dt className="text-slate-500">Document</dt>
                  <dd className="break-all font-semibold text-slate-800">{citation.document_id}</dd>
                  {meta.section && (
                    <>
                      <dt className="text-slate-500">Section</dt>
                      <dd className="font-semibold text-slate-800">{meta.section}</dd>
                    </>
                  )}
                  <dt className="text-slate-500">Chunk</dt>
                  <dd className="break-all font-mono text-slate-700">{citation.chunk_id}</dd>
                  {meta.parent_id && (
                    <>
                      <dt className="text-slate-500">Section parente</dt>
                      <dd className="break-all font-mono text-slate-700">{meta.parent_id}</dd>
                    </>
                  )}
                </dl>
                {meta.raw_scores && Object.keys(meta.raw_scores).length > 0 && (
                  <table className="w-full border-t border-slate-100 pt-2 text-xs">
                    <caption className="pt-2 text-left text-[11px] font-medium uppercase tracking-wider text-slate-500">
                      Scores bruts par étape
                    </caption>
                    <tbody>
                      {Object.entries(meta.raw_scores).map(([name, value]) => (
                        <tr key={name}>
                          <th scope="row" className="py-0.5 pr-3 text-left font-normal text-slate-500">
                            {SCORE_NAMES[name] ?? name}
                          </th>
                          <td className="py-0.5 text-right font-mono text-slate-800">{value.toFixed(4)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </section>

              {meta.chunk_content && (
                <section className="space-y-2">
                  <h3 className="text-xs font-medium uppercase tracking-wider text-slate-500">Chunk retrouvé (indexé dans Qdrant)</h3>
                  <p className="whitespace-pre-wrap rounded-xl border border-blue-200 bg-blue-50 p-3 font-mono text-xs leading-relaxed text-slate-800">
                    {meta.chunk_content}
                  </p>
                </section>
              )}

              <section className="space-y-2">
                <h3 className="text-xs font-medium uppercase tracking-wider text-slate-500">
                  Extrait [{citation.index}] envoyé au LLM (section parente)
                </h3>
                <p className="select-text whitespace-pre-wrap rounded-xl border border-slate-200 bg-slate-50 p-4 font-mono text-xs leading-relaxed text-slate-800">
                  {citation.content_snippet}
                </p>
              </section>
            </>
          )}

          {meta.kind === "sql" && (
            <section className="space-y-3">
              <p className="text-xs text-slate-600">
                Requête écrite par le moteur d&apos;analyse (ou par le LLM), validée (SELECT seul, liste blanche, LIMIT) puis exécutée avec le rôle
                PostgreSQL en lecture seule <span className="font-mono">retailbi_reader</span>.
              </p>
              <SqlChart columns={meta.columns} rows={meta.rows} synthetic={meta.synthetic} labels={meta.labels} />
              <SqlResultPanel
                sql={citation.content_snippet}
                tables={meta.tables}
                columns={meta.columns}
                rows={meta.rows}
                rowCount={meta.row_count}
                synthetic={meta.synthetic}
                labels={meta.labels}
                maxRows={50}
              />
            </section>
          )}
        </div>

        <footer className="flex gap-3 border-t border-slate-200 bg-slate-50 px-6 py-4">
          <button
            type="button"
            onClick={() => void copy()}
            className="inline-flex flex-1 items-center justify-center gap-2 rounded-lg bg-blue-600 px-4 py-2.5 text-sm font-medium text-white shadow-sm transition hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:ring-offset-2"
          >
            {copied ? <Check className="h-4 w-4" aria-hidden /> : <Copy className="h-4 w-4" aria-hidden />}
            {copied ? "Référence copiée" : "Copier la référence"}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-300 bg-white px-4 py-2.5 text-sm font-medium text-slate-700 transition hover:bg-slate-100"
          >
            Fermer
          </button>
        </footer>
      </aside>
    </div>
  );
}
