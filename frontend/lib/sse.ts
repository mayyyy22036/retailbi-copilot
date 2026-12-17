import type { ChunkCitation, JsonValue, ServerPacket, StreamStep } from "./types";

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
