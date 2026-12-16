"use client";

import { memo } from "react";
import { Database } from "lucide-react";

import { cn } from "@/lib/cn";
import { confidenceLevel } from "@/lib/citations";
import { fmtPercent } from "@/lib/format";
import type { ChunkCitation } from "@/lib/types";

const LEVEL_STYLE = {
  high: "border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100",
  medium: "border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100",
  low: "border-rose-300 bg-rose-50 text-rose-800 hover:bg-rose-100",
} as const;

interface CitationBadgeProps {
  citation: ChunkCitation;
  onOpen: (citation: ChunkCitation) => void;
  /** "inline" : pastille [n] dans le texte ; "list" : pastille détaillée sous la réponse. */
  variant?: "inline" | "list";
}

export const CitationBadge = memo(function CitationBadge({ citation, onOpen, variant = "inline" }: CitationBadgeProps) {
  const isSql = citation.metadata.kind === "sql";
  const style = isSql
    ? "border-indigo-300 bg-indigo-50 text-indigo-800 hover:bg-indigo-100"
    : citation.score === null
      ? "border-slate-300 bg-slate-50 text-slate-700 hover:bg-slate-100"
      : LEVEL_STYLE[confidenceLevel(citation.score)];
  const label = isSql ? "SQL" : String(citation.index);
  const section = citation.metadata.kind === "document" ? citation.metadata.section : null;
  const title = isSql
    ? "Voir la requête SQL exécutée et son résultat"
    : `Extrait [${citation.index}] · ${citation.document_id}${section ? ` · ${section}` : ""} · score ${fmtPercent(citation.score)}`;

  if (variant === "inline") {
    return (
      <button
        type="button"
        onClick={() => onOpen(citation)}
        title={title}
        aria-label={title}
        className={cn(
          "mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded-md border px-1 align-text-top text-[11px] font-bold leading-none transition focus:outline-none focus:ring-2 focus:ring-blue-400",
          style,
        )}
      >
        {label}
      </button>
    );
  }

  return (
    <button
      type="button"
      onClick={() => onOpen(citation)}
      title={title}
      className={cn(
        "inline-flex max-w-full items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition focus:outline-none focus:ring-2 focus:ring-blue-400",
        style,
      )}
    >
      {isSql ? <Database className="h-3.5 w-3.5" aria-hidden /> : <span className="font-bold">[{label}]</span>}
      <span className="max-w-[180px] truncate">{isSql ? "Requête SQL + résultat" : section ?? citation.document_id}</span>
      {!isSql && <span className="font-mono text-[10px] opacity-80">{fmtPercent(citation.score)}</span>}
    </button>
  );
});
