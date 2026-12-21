"use client";

/**
 * Volet latéral d'inspection d'une source : extrait exact envoyé au modèle, passage retrouvé, score de pertinence
 * et scores bruts de chaque étape de la recherche ; pour une réponse chiffrée : requête validée et résultat.
 */

import { useEffect, useRef, useState } from "react";
import { Check, Copy, Database, FileText, X } from "lucide-react";

import { cn } from "@/lib/cn";
import { confidenceLevel } from "@/lib/citations";
import { fmtPercent } from "@/lib/format";
import type { ChunkCitation } from "@/lib/types";

import { SqlChart } from "./SqlChart";
import { SqlResultPanel } from "./SqlResultPanel";
import { Chip } from "./ui/primitives";

export const LEVEL = {
  high: { label: "Élevée", bar: "bg-ok", tone: "ok" },
  medium: { label: "Moyenne", bar: "bg-warn", tone: "warn" },
  low: { label: "Faible", bar: "bg-bad", tone: "bad" },
} as const;

const SCORE_NAMES: Record<string, string> = {
  cross: "Cross-Encoder brut (bge-reranker-base)",
  cosine: "Similarité dense (bge-m3)",
  bm25: "BM25 (mots-clés)",
  rrf: "Fusion RRF",
};

interface SourceDrawerProps {
  citation: ChunkCitation | null;
  onClose: () => void;
}

function referenceText(c: ChunkCitation): string {
  if (c.metadata.kind === "sql") return `Retail Intelligence · requête SQL (lecture seule)\n${c.content_snippet}`;
  const section = c.metadata.section ? ` · section « ${c.metadata.section} »` : "";
  return `[${c.index}] ${c.document_id}${section} · passage ${c.chunk_id} · pertinence ${fmtPercent(c.score)}`;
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
      <button type="button" aria-label="Fermer le volet" onClick={onClose} className="absolute inset-0 h-full w-full cursor-default bg-[#03060C]/70 backdrop-blur-[2px]" />
      <aside className="absolute inset-y-0 right-0 flex w-full max-w-xl animate-slide-in flex-col border-l border-line bg-panel shadow-pop">
        <header className="flex items-center justify-between gap-3 border-b border-line px-6 py-4">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className={cn("flex h-7 w-7 items-center justify-center rounded-ctl", isSql ? "bg-cyan-bg text-cyan-fg" : "bg-brand-soft text-brand-fg")}>
              {isSql ? <Database className="h-4 w-4" aria-hidden /> : <FileText className="h-4 w-4" aria-hidden />}
            </span>
            <div className="min-w-0">
              <p className="eyebrow">{isSql ? "Preuve chiffrée" : `Source ${citation.index}`}</p>
              <h2 id="drawer-title" className="truncate text-[15px] font-semibold text-fg">
                {isSql ? "Requête exécutée sur la base" : citation.document_id}
              </h2>
            </div>
          </div>
          <button ref={closeRef} type="button" onClick={onClose} aria-label="Fermer" className="icon-btn">
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="flex-1 space-y-5 overflow-y-auto p-6">
          {meta.kind === "document" && (
            <>
              <section className="space-y-3 rounded-panel border border-line bg-sunk p-4">
                <div className="flex items-center justify-between gap-2">
                  <span className="eyebrow">
                    {meta.score_kind === "cosinus"
                      ? "Pertinence (similarité, sans reranker)"
                      : meta.score_kind === "cross-encoder-calibre"
                        ? "Pertinence (calibrée sur le jeu de référence)"
                        : "Pertinence (score du reranker)"}
                  </span>
                  {level && (
                    <Chip tone={level.tone} className="num">
                      {fmtPercent(citation.score)} · {level.label}
                    </Chip>
                  )}
                </div>
                {citation.score !== null && level && (
                  <div
                    className="h-1.5 w-full overflow-hidden rounded-full bg-[#141D30]"
                    role="meter"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={Math.round(citation.score * 100)}
                    aria-label="Score de pertinence"
                  >
                    <div className={cn("h-full rounded-full", level.bar)} style={{ width: `${Math.max(2, citation.score * 100)}%` }} />
                  </div>
                )}
                <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
                  <dt className="text-mute">Document</dt>
                  <dd className="break-all font-medium text-fg">{citation.document_id}</dd>
                  {meta.section && (
                    <>
                      <dt className="text-mute">Section</dt>
                      <dd className="font-medium text-fg">{meta.section}</dd>
                    </>
                  )}
                  <dt className="text-mute">Passage</dt>
                  <dd className="break-all font-mono text-fg-3">{citation.chunk_id}</dd>
                  {meta.parent_id && (
                    <>
                      <dt className="text-mute">Section parente</dt>
                      <dd className="break-all font-mono text-fg-3">{meta.parent_id}</dd>
                    </>
                  )}
                </dl>
                {meta.raw_scores && Object.keys(meta.raw_scores).length > 0 && (
                  <table className="w-full text-xs">
                    <caption className="eyebrow pb-1.5 pt-2 text-left">Scores bruts par étape</caption>
                    <tbody>
                      {Object.entries(meta.raw_scores).map(([name, value]) => (
                        <tr key={name} className="border-t border-line-soft">
                          <th scope="row" className="py-1 pr-3 text-left font-normal text-fg-3">
                            {SCORE_NAMES[name] ?? name}
                          </th>
                          <td className="num py-1 text-right text-fg">{value.toFixed(4)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </section>

              {meta.chunk_content && (
                <section className="space-y-2">
                  <h3 className="eyebrow">Passage retrouvé dans l&apos;index</h3>
                  <p className="whitespace-pre-wrap rounded-panel border border-brand/30 bg-brand-soft/40 p-3.5 text-[12.5px] leading-relaxed text-fg-2">
                    {meta.chunk_content}
                  </p>
                </section>
              )}

              <section className="space-y-2">
                <h3 className="eyebrow">Extrait [{citation.index}] transmis au modèle</h3>
                <p className="select-text whitespace-pre-wrap rounded-panel border border-line bg-code p-4 font-mono text-xs leading-relaxed text-fg-2">
                  {citation.content_snippet}
                </p>
              </section>
            </>
          )}

          {meta.kind === "sql" && (
            <section className="space-y-4">
              <p className="text-[12.5px] leading-relaxed text-fg-3">
                Requête écrite par le moteur d&apos;analyse, validée (lecture seule, tables autorisées, limite de lignes) puis exécutée avec
                un rôle PostgreSQL qui ne peut rien modifier.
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

        <footer className="flex gap-3 border-t border-line px-6 py-4">
          <button type="button" onClick={() => void copy()} className="btn btn-primary flex-1 justify-center">
            {copied ? <Check className="h-4 w-4" aria-hidden /> : <Copy className="h-4 w-4" aria-hidden />}
            {copied ? "Référence copiée" : "Copier la référence"}
          </button>
          <button type="button" onClick={onClose} className="btn">
            Fermer
          </button>
        </footer>
      </aside>
    </div>
  );
}
