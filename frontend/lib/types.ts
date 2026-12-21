/**
 * Contrat SSE entre l'API FastAPI (POST /api/v1/chat/stream) et le frontend.
 * Union discriminée sur `type` : TypeScript vérifie que chaque paquet est traité.
 */

export type JsonValue = string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };

export interface DocumentMetadata {
  kind: "document";
  section?: string | null;
  parent_id?: string | null;
  chunk_content?: string | null;
  score_kind?: "cross-encoder" | "cross-encoder-calibre" | "cosinus" | "aucun";
  raw_scores?: Record<string, number>;
}

export interface SqlMetadata {
  kind: "sql";
  tables: string[];
  columns: string[];
  rows: JsonValue[][];
  row_count: number;
  synthetic: boolean;
  /** Libellés métier des colonnes (« colour_group_name » -> « Couleur »). */
  labels?: Record<string, string>;
}

export interface ChunkCitation {
  /** Numéro de l'extrait dans le prompt : la réponse le cite sous la forme [index]. 0 = la requête SQL. */
  index: number;
  chunk_id: string;
  document_id: string;
  /** Score Cross-Encoder normalisé dans [0, 1] ; null pour la requête SQL. */
  score: number | null;
  /** Texte exact envoyé au LLM pour cet extrait (ou la requête SQL). */
  content_snippet: string;
  metadata: DocumentMetadata | SqlMetadata;
}

export interface SqlResult {
  sql: string;
  tables: string[];
  columns: string[];
  rows: JsonValue[][];
  rowCount: number;
  synthetic: boolean;
  /** Libellés métier des colonnes, affichés à la place des noms SQL. */
  labels?: Record<string, string>;
  /** Le résultat a atteint la limite de lignes : il manque peut-être la fin. */
  truncated?: boolean;
}

export type StreamStep = "searching" | "reranking" | "sql" | "generating";

export type ServerPacket =
  | { type: "status"; step: StreamStep; message: string }
  | { type: "sources"; citations: ChunkCitation[]; timings?: Record<string, number> }
  | { type: "sql"; sql: string; tables: string[] }
  | {
      type: "rows";
      columns: string[];
      rows: JsonValue[][];
      row_count: number;
      synthetic: boolean;
      labels?: Record<string, string>;
      truncated?: boolean;
    }
  | { type: "token"; content: string }
  | {
      type: "done";
      total_latency_ms: number;
      ttft_ms: number | null;
      answer_kind: "sql" | "doc";
      average_confidence: number | null;
      timings: Record<string, number>;
      /** Réponse reprise du cache (exact ou sémantique), sinon absent. */
      cache?: CacheInfo;
      /** Jetons et coût ESTIMÉS par l'API (US-09). */
      usage?: UsageInfo;
      trace_id?: string;
    }
  | { type: "error"; stage: string; message: string };

export interface CacheInfo {
  hit: boolean;
  kind?: "exact" | "semantic";
  similarity?: number;
  matchedQuestion?: string;
  ageS?: number;
}

export interface UsageInfo {
  inputTokens: number;
  outputTokens: number;
  estimated: boolean;
  costUsd: number;
  model?: string | null;
}

export type MessageStatus = "streaming" | "done" | "stopped" | "error";

export interface Telemetry {
  /** Mesuré dans le navigateur : envoi de la question -> premier token affiché. */
  clientTtftMs?: number;
  /** Mesuré dans le navigateur : envoi -> paquet done (ou Stop). */
  clientTotalMs?: number;
  /** Mesurés par l'API (timings du CopilotService). */
  serverTtftMs?: number | null;
  serverTotalMs?: number;
  stageTimings?: Record<string, number>;
  /** Détail de la recherche hybride (encode, dense, BM25, RRF, rerank), envoyé avec les sources. */
  retrievalTimings?: Record<string, number>;
  tokenCount: number;
  averageConfidence?: number | null;
  cache?: CacheInfo;
  usage?: UsageInfo;
  traceId?: string;
}

export interface ChatMessage {
  id: string;
  /** Heure d'envoi (ms depuis l'époque), pour l'historique de la session. */
  createdAt?: number;
  role: "user" | "assistant";
  content: string;
  status?: MessageStatus;
  citations?: ChunkCitation[];
  sqlResult?: SqlResult;
  answerKind?: "sql" | "doc";
  errorMessage?: string;
  telemetry?: Telemetry;
}

export type StreamStatus = "idle" | StreamStep | "streaming" | "done" | "stopped" | "error";

export interface StreamState {
  status: StreamStatus;
  statusMessage: string;
}
