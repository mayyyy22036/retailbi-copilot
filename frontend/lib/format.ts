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

const nf0 = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });
const nf2 = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 2 });

export const fmtInt = (v: number | null | undefined): string => (typeof v === "number" ? nf0.format(v) : "n/a");

/** 1 234 567 -> « 1,23 M » ; 12 345 -> « 12,3 k ». */
export function fmtCompact(v: number | null | undefined): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "n/a";
  const a = Math.abs(v);
  if (a >= 1e9) return `${nf2.format(v / 1e9)} Md`;
  if (a >= 1e6) return `${nf2.format(v / 1e6)} M`;
  if (a >= 1e4) return `${nf1.format(v / 1e3)} k`;
  if (a >= 100) return nf0.format(v);
  if (a >= 1) return nf2.format(v);
  return v.toLocaleString("fr-FR", { maximumSignificantDigits: 3 });
}

/** Évolution signée : +8,4 % ; null -> « non définie » (jamais 0 %). */
export function fmtGrowth(v: number | null | undefined): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "non définie";
  return `${v > 0 ? "+" : v < 0 ? "−" : ""}${nf1.format(Math.abs(v))} %`;
}

export const fmtShare = (v: number | null | undefined): string => (typeof v === "number" ? `${nf1.format(v)} %` : "n/a");

const MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];

/** « 2020-09-22 » -> « 22 sept. 2020 » (sans fuseau : la date reste la date). */
export function fmtDate(iso: string | null | undefined, withYear = true): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? "");
  if (!m) return iso ?? "n/a";
  const [, y, mo, d] = m;
  return `${Number(d)} ${MONTHS[Number(mo) - 1] ?? mo}${withYear ? ` ${y}` : ""}`;
}

export function fmtMonth(iso: string | null | undefined): string {
  const m = /^(\d{4})-(\d{2})/.exec(iso ?? "");
  if (!m) return iso ?? "n/a";
  return `${MONTHS[Number(m[2]) - 1] ?? m[2]} ${m[1]}`;
}

export function fmtSeconds(ms: number | null | undefined): string {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "n/a";
  return ms < 1000 ? `${nf0.format(ms)} ms` : `${nf2.format(ms / 1000)} s`;
}

export function fmtClock(epochS: number | null | undefined): string {
  if (typeof epochS !== "number") return "n/a";
  return new Date(epochS * 1000).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/** Étapes du tracing (/api/v1/metrics, /metrics/traces), dans l'ordre du pipeline. */
export const TRACE_STEPS: { key: string; label: string }[] = [
  { key: "cache_lookup", label: "Recherche dans le cache" },
  { key: "embedding", label: "Encodage de la question" },
  { key: "retrieval", label: "Recherche hybride (dense + BM25 + RRF)" },
  { key: "rerank", label: "Reranking Cross-Encoder" },
  { key: "sql_generation", label: "Écriture du SQL (LLM)" },
  { key: "sql_execution", label: "Exécution PostgreSQL" },
  { key: "synthesis", label: "Rédaction de la réponse (LLM)" },
];
