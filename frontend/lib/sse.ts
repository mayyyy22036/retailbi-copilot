import type { CacheInfo, ChunkCitation, JsonValue, ServerPacket, StreamStep, UsageInfo } from "./types";

const STEPS: readonly StreamStep[] = ["searching", "reranking", "sql", "generating"];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isCitation(value: unknown): value is ChunkCitation {
  return (
    isRecord(value) &&
    typeof value.chunk_id === "string" &&
    typeof value.document_id === "string" &&
    typeof value.content_snippet === "string" &&
    (value.score === null || typeof value.score === "number") &&
    isRecord(value.metadata)
  );
}

function stringRecord(value: unknown): Record<string, string> {
  if (!isRecord(value)) return {};
  return Object.fromEntries(Object.entries(value).filter((e): e is [string, string] => typeof e[1] === "string"));
}

/** Champ `cache` du paquet done (fil observabilité) : seulement s'il s'agit d'un hit. */
export function parseCache(value: unknown): CacheInfo | undefined {
  if (!isRecord(value) || value.hit !== true) return undefined;
  return {
    hit: true,
    ...(value.kind === "exact" || value.kind === "semantic" ? { kind: value.kind } : {}),
    ...(typeof value.similarity === "number" ? { similarity: value.similarity } : {}),
    ...(typeof value.matched_question === "string" ? { matchedQuestion: value.matched_question } : {}),
    ...(typeof value.age_s === "number" ? { ageS: value.age_s } : {}),
  };
}

export function parseUsage(value: unknown): UsageInfo | undefined {
  if (!isRecord(value)) return undefined;
  const n = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0);
  return {
    inputTokens: n(value.input_tokens),
    outputTokens: n(value.output_tokens),
    estimated: value.estimated !== false,
    costUsd: n(value.cost_usd),
    model: typeof value.model === "string" ? value.model : null,
  };
}

/**
 * Valide un paquet SSE reçu (JSON.parse renvoie `unknown`, jamais `any`).
 * Retourne null si le paquet est inconnu ou mal formé : il est ignoré au lieu de casser l'interface.
 */
export function parsePacket(raw: string): ServerPacket | null {
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!isRecord(data) || typeof data.type !== "string") return null;

  switch (data.type) {
    case "status":
      return {
        type: "status",
        step: STEPS.includes(data.step as StreamStep) ? (data.step as StreamStep) : "searching",
        message: typeof data.message === "string" ? data.message : "",
      };
    case "sources":
      return Array.isArray(data.citations)
        ? {
            type: "sources",
            citations: data.citations.filter(isCitation),
            ...(isRecord(data.timings) ? { timings: data.timings as Record<string, number> } : {}),
          }
        : null;
    case "sql":
      return typeof data.sql === "string"
        ? { type: "sql", sql: data.sql, tables: Array.isArray(data.tables) ? data.tables.map(String) : [] }
        : null;
    case "rows":
      return Array.isArray(data.columns) && Array.isArray(data.rows)
        ? {
            type: "rows",
            columns: data.columns.map(String),
            rows: data.rows as JsonValue[][],
            row_count: typeof data.row_count === "number" ? data.row_count : data.rows.length,
            synthetic: data.synthetic === true,
            labels: stringRecord(data.labels),
            truncated: data.truncated === true,
          }
        : null;
    case "token":
      return typeof data.content === "string" ? { type: "token", content: data.content } : null;
    case "done":
      return {
        type: "done",
        total_latency_ms: typeof data.total_latency_ms === "number" ? data.total_latency_ms : 0,
        ttft_ms: typeof data.ttft_ms === "number" ? data.ttft_ms : null,
        answer_kind: data.answer_kind === "sql" ? "sql" : "doc",
        average_confidence: typeof data.average_confidence === "number" ? data.average_confidence : null,
        timings: isRecord(data.timings) ? (data.timings as Record<string, number>) : {},
        ...(parseCache(data.cache) ? { cache: parseCache(data.cache) } : {}),
        ...(parseUsage(data.usage) ? { usage: parseUsage(data.usage) } : {}),
        ...(typeof data.trace_id === "string" ? { trace_id: data.trace_id } : {}),
      };
    case "error":
      return {
        type: "error",
        stage: typeof data.stage === "string" ? data.stage : "inconnu",
        message: typeof data.message === "string" ? data.message : "Erreur inconnue.",
      };
    default:
      return null;
  }
}
