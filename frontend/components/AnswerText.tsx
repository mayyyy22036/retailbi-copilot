"use client";

import { memo, useMemo } from "react";

import { splitCitations } from "@/lib/citations";
import { parseInline } from "@/lib/inline";
import type { ChunkCitation } from "@/lib/types";

import { CitationBadge } from "./CitationBadge";

interface AnswerTextProps {
  text: string;
  citations: readonly ChunkCitation[];
  onOpenCitation: (citation: ChunkCitation) => void;
  showCursor: boolean;
  /** Pastille ajoutée en fin de réponse (réponse chiffrée : la requête SQL est la preuve). */
  trailingCitation?: ChunkCitation;
}

/** Texte de la réponse : les références [1], [2] deviennent des pastilles cliquables. */
export const AnswerText = memo(function AnswerText({ text, citations, onOpenCitation, showCursor, trailingCitation }: AnswerTextProps) {
  const segments = useMemo(() => splitCitations(text, citations), [text, citations]);
  return (
    <div className="whitespace-pre-wrap text-[15px] leading-[1.65] text-fg">
      {segments.map((seg, i) =>
        seg.kind === "text" ? (
          <span key={i}>
            {parseInline(seg.text).map((part, j) =>
              part.kind === "strong" ? (
                <strong key={j} className="font-semibold text-white">
                  {part.text}
                </strong>
              ) : part.kind === "code" ? (
                <code key={j} className="rounded-chip bg-[#121A2B] px-1 py-0.5 font-mono text-[12.5px] text-cyan-fg">
                  {part.text}
                </code>
              ) : (
                <span key={j}>{part.text}</span>
              ),
            )}
          </span>
        ) : seg.citation ? (
          <CitationBadge key={i} citation={seg.citation} onOpen={onOpenCitation} />
        ) : (
          <span
            key={i}
            title="Cette référence ne correspond à aucun extrait fourni au LLM"
            className="mx-0.5 rounded-chip border border-dashed border-bad px-1 text-[11px] font-bold text-bad-fg"
          >
            [{seg.index}?]
          </span>
        ),
      )}
      {trailingCitation && !showCursor && <CitationBadge citation={trailingCitation} onOpen={onOpenCitation} />}
      {showCursor && (
        <span aria-hidden className="ml-0.5 inline-block h-4 w-1.5 animate-pulse rounded-sm bg-ai align-middle" />
      )}
    </div>
  );
});
