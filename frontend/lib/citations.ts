import type { ChunkCitation } from "./types";

export type AnswerSegment =
  | { kind: "text"; text: string }
  | { kind: "citation"; index: number; citation: ChunkCitation | undefined };

const CITATION_RE = /\[(\d{1,2})\]/g;

/**
 * Découpe la réponse du LLM en texte + pastilles : "… client-jour [1]." -> [texte, pastille 1, texte].
 * Une référence [n] sans extrait n° n est gardée comme pastille « introuvable » (citation inventée = alerte).
 */
export function splitCitations(text: string, citations: readonly ChunkCitation[]): AnswerSegment[] {
  const byIndex = new Map(citations.map((c) => [c.index, c]));
  const segments: AnswerSegment[] = [];
  let last = 0;
  for (const match of text.matchAll(CITATION_RE)) {
    const start = match.index ?? 0;
    if (start > last) segments.push({ kind: "text", text: text.slice(last, start) });
    const index = Number(match[1]);
    segments.push({ kind: "citation", index, citation: byIndex.get(index) });
    last = start + match[0].length;
  }
  if (last < text.length) segments.push({ kind: "text", text: text.slice(last) });
  return segments;
}

/** Numéros [n] réellement cités dans la réponse. */
export function citedIndexes(text: string): Set<number> {
  return new Set(Array.from(text.matchAll(CITATION_RE), (m) => Number(m[1])));
}

/**
 * Confiance affichée : moyenne des scores Cross-Encoder des extraits CITÉS par la réponse ;
 * à défaut (réponse SQL, aucune citation), moyenne de tous les extraits fournis au LLM.
 */
export function averageConfidence(text: string, citations: readonly ChunkCitation[]): number | null {
  const cited = citedIndexes(text);
  const scored = citations.filter((c): c is ChunkCitation & { score: number } => typeof c.score === "number");
  const pool = scored.some((c) => cited.has(c.index)) ? scored.filter((c) => cited.has(c.index)) : scored;
  if (pool.length === 0) return null;
  return pool.reduce((sum, c) => sum + c.score, 0) / pool.length;
}

export type ConfidenceLevel = "high" | "medium" | "low";

/** Seuils des slides du prof : vert > 0,85 ; ambre 0,70–0,85 ; rouge < 0,70. */
export function confidenceLevel(score: number): ConfidenceLevel {
  if (score >= 0.85) return "high";
  if (score >= 0.7) return "medium";
  return "low";
}
