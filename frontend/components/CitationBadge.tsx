"use client";

import { memo } from "react";
import { Database } from "lucide-react";

import { cn } from "@/lib/cn";
import { confidenceLevel } from "@/lib/citations";
import { fmtPercent } from "@/lib/format";
import type { ChunkCitation } from "@/lib/types";

const LEVEL_STYLE = {
  high: "border-ok-line bg-ok-bg text-ok-fg hover:border-ok",
  medium: "border-warn-line bg-warn-bg text-warn-fg hover:border-warn",
  low: "border-bad-line bg-bad-bg text-bad-fg hover:border-bad",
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
    ? "border-[#1E4A55] bg-cyan-bg text-cyan-fg hover:border-s3"
    : citation.score === null
      ? "border-ai-line bg-ai-bg text-[#CBBEFF] hover:bg-ai-hover"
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
          "mx-0.5 inline-flex h-4 min-w-[18px] items-center justify-center rounded-chip border px-1 align-[1px] text-[10.5px] font-semibold leading-none transition focus:outline-none focus-visible:ring-2 focus-visible:ring-brand/60",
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
        "inline-flex max-w-full items-center gap-1.5 rounded-ctl border px-2.5 py-1 text-xs font-medium transition focus:outline-none focus-visible:ring-2 focus-visible:ring-brand/60",
        style,
      )}
    >
      {isSql ? <Database className="h-3.5 w-3.5" aria-hidden /> : <span className="font-bold">[{label}]</span>}
      <span className="max-w-[180px] truncate">{isSql ? "Requête SQL + résultat" : section ?? citation.document_id}</span>
      {!isSql && <span className="font-mono text-[10px] opacity-80">{fmtPercent(citation.score)}</span>}
    </button>
  );
});
