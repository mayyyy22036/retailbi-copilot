import type { JsonValue } from "./types";

export const fmtMs = (ms: number | null | undefined): string =>
  typeof ms === "number" && Number.isFinite(ms) ? `${Math.round(ms).toLocaleString("fr-FR")} ms` : "n/a";

export const fmtPercent = (score: number | null | undefined): string =>
  typeof score === "number" ? `${Math.round(score * 100)} %` : "n/a";

export const fmtCell = (value: JsonValue): string => {
  if (value === null) return "∅";
  if (typeof value === "number") return value.toLocaleString("fr-FR", { maximumFractionDigits: 4 });
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
};

/** Noms lisibles des étapes chronométrées par l'API. */
export const STAGE_LABELS: Record<string, string> = {
  encode_ms: "Encodage de la question (bge-m3)",
  dense_ms: "Recherche dense (Qdrant)",
  sparse_ms: "Recherche BM25",
  rrf_ms: "Fusion RRF",
  rerank_ms: "Reranking Cross-Encoder",
  retrieval_ms: "Recherche hybride (total)",
  sql_total_ms: "Génération + validation SQL",
  sql_llm_ms: "LLM : écriture du SQL",
  sql_exec_ms: "Exécution PostgreSQL",
  llm_quota_wait_ms: "dont attente quota LLM (429)",
  answer_first_chunk_ms: "LLM : délai du 1er mot",
  answer_ms: "Rédaction de la réponse (LLM)",
};
