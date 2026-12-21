/**
 * Client REST de l'API (tout sauf le chat, qui passe par SSE).
 * Chaque réponse JSON est lue comme `unknown` puis convertie champ par champ : un champ absent devient null,
 * jamais une valeur inventée. Les routes viennent des fils KPI/observabilité, analyses et S4.
 */

import { API_URL, API_V1 } from "./config";
import type { JsonValue } from "./types";

export type Dict = Record<string, unknown>;

export const isRecord = (v: unknown): v is Dict => typeof v === "object" && v !== null && !Array.isArray(v);
export const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
export const str = (v: unknown): string | null => (typeof v === "string" ? v : null);
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request(url: string, init?: RequestInit): Promise<unknown> {
  let res: Response;
  try {
    res = await fetch(url, { cache: "no-store", ...init });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError("API injoignable", 0);
  }
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (!res.ok) {
    const detail = isRecord(body) && typeof body.detail === "string" ? body.detail : res.statusText;
    throw new ApiError(`HTTP ${res.status} : ${detail}`, res.status);
  }
  return body;
}

// --------------------------------------------------------------------------- KPI (US-19)
export type Grain = "jour" | "semaine" | "mois" | "annee";
export type KpiId = "ca" | "volume" | "prix_moyen" | "panier_moyen" | "clients_actifs" | "rotation_stock";

export interface KpiPoint {
  periodStart: string;
  periodEnd: string;
  complete: boolean;
  values: Record<KpiId, number | null>;
}

export interface KpiSeries {
  grain: Grain;
  channel: number;
  series: KpiPoint[];
  firstDay: string | null;
  lastDay: string | null;
  notes: string[];
}

export interface KpiValue {
  id: KpiId;
  label: string;
  unit: string;
  value: number | null;
  previous: number | null;
  growthPct: number | null;
  synthetic: boolean;
  formula: string | null;
}

export interface KpiSummary {
  period: { start: string; end: string } | null;
  previousPeriod: { start: string; end: string } | null;
  kpis: KpiValue[];
  note: string | null;
}

export const KPI_IDS: readonly KpiId[] = ["ca", "volume", "prix_moyen", "panier_moyen", "clients_actifs", "rotation_stock"];

const period = (v: unknown) =>
  isRecord(v) && typeof v.start === "string" && typeof v.end === "string" ? { start: v.start, end: v.end } : null;

export async function getKpiSeries(grain: Grain, channel = 0, signal?: AbortSignal): Promise<KpiSeries> {
  const body = await request(`${API_V1}/kpi?grain=${grain}&channel=${channel}`, { signal });
  const d = isRecord(body) ? body : {};
  const range = isRecord(d.data_range) ? d.data_range : {};
  return {
    grain,
    channel,
    series: arr(d.series)
      .filter(isRecord)
      .map((r) => ({
        periodStart: str(r.period_start) ?? "",
        periodEnd: str(r.period_end) ?? "",
        complete: r.complete === true,
        values: Object.fromEntries(KPI_IDS.map((k) => [k, num(r[k])])) as Record<KpiId, number | null>,
      }))
      .filter((p) => p.periodStart),
    firstDay: str(range.first_day),
    lastDay: str(range.last_day),
    notes: arr(d.notes).filter((n): n is string => typeof n === "string"),
  };
}

export async function getKpiSummary(grain: Grain = "mois", channel = 0, signal?: AbortSignal): Promise<KpiSummary> {
  const body = await request(`${API_V1}/kpi/summary?grain=${grain}&channel=${channel}`, { signal });
  const d = isRecord(body) ? body : {};
  return {
    period: period(d.period),
    previousPeriod: period(d.previous_period),
    note: str(d.note),
    kpis: arr(d.kpis)
      .filter(isRecord)
      .filter((k) => KPI_IDS.includes(k.id as KpiId))
      .map((k) => ({
        id: k.id as KpiId,
        label: str(k.label) ?? String(k.id),
        unit: str(k.unit) ?? "",
        value: num(k.value),
        previous: num(k.previous),
        growthPct: num(k.growth_pct),
        synthetic: k.synthetic === true,
        formula: str(k.formula),
      })),
  };
}

// --------------------------------------------------------------------------- Observabilité (US-09, US-10)
export interface Pcts {
  p50: number | null;
  p95: number | null;
  n: number;
}

export interface Metrics {
  requests: number;
  ok: number;
  errors: number;
  cancelled: number;
  cacheHitRate: number | null;
  ttft: Pcts;
  total: Pcts;
  ttftHits: Pcts;
  ttftMisses: Pcts;
  totalHits: Pcts;
  totalMisses: Pcts;
  steps: Record<string, Pcts>;
  tokens: { input: number; output: number };
  costUsd: number;
  targets: { ttftMs: number; totalP95Ms: number };
  meets: { ttftP50: boolean | null; totalP95: boolean | null };
  cache: { enabled: boolean; reachable: boolean | null; backend: string | null; threshold: number | null };
  langfuse: boolean;
}

const pcts = (v: unknown): Pcts => {
  const d = isRecord(v) ? v : {};
  return { p50: num(d.p50), p95: num(d.p95), n: num(d.n) ?? 0 };
};
const bool = (v: unknown): boolean | null => (typeof v === "boolean" ? v : null);

export async function getMetrics(last = 200, signal?: AbortSignal): Promise<Metrics> {
  const body = await request(`${API_V1}/metrics?last=${last}`, { signal });
  const d = isRecord(body) ? body : {};
  const tokens = isRecord(d.tokens) ? d.tokens : {};
  const targets = isRecord(d.targets) ? d.targets : {};
  const meets = isRecord(d.meets) ? d.meets : {};
  const cache = isRecord(d.cache) ? d.cache : {};
  const steps = isRecord(d.steps) ? d.steps : {};
  return {
    requests: num(d.requests) ?? 0,
    ok: num(d.ok) ?? 0,
    errors: num(d.errors) ?? 0,
    cancelled: num(d.cancelled) ?? 0,
    cacheHitRate: num(d.cache_hit_rate),
    ttft: pcts(d.ttft_ms),
    total: pcts(d.total_ms),
    ttftHits: pcts(d.ttft_ms_hits),
    ttftMisses: pcts(d.ttft_ms_misses),
    totalHits: pcts(d.total_ms_hits),
    totalMisses: pcts(d.total_ms_misses),
    steps: Object.fromEntries(Object.entries(steps).map(([k, v]) => [k, pcts(v)])),
    tokens: { input: num(tokens.input) ?? 0, output: num(tokens.output) ?? 0 },
    costUsd: num(d.cost_usd) ?? 0,
    targets: { ttftMs: num(targets.ttft_ms) ?? 800, totalP95Ms: num(targets.total_p95_ms) ?? 3500 },
    meets: { ttftP50: bool(meets.ttft_p50), totalP95: bool(meets.total_p95) },
    cache: {
      enabled: cache.enabled === true,
      reachable: bool(cache.reachable),
      backend: str(cache.backend),
      threshold: num(cache.threshold),
    },
    langfuse: isRecord(d.langfuse) && d.langfuse.enabled === true,
  };
}

export interface TraceSummary {
  traceId: string;
  startedAt: number | null;
  question: string;
  status: "ok" | "error" | "cancelled";
  errorStage: string | null;
  answerKind: string | null;
  cacheKind: string | null;
  cacheSimilarity: number | null;
  steps: Record<string, number>;
  ttftMs: number | null;
  totalMs: number | null;
  inputTokens: number;
  outputTokens: number;
  model: string | null;
  sql: string | null;
  rowCount: number | null;
  /** Début de la réponse (300 caractères au plus). */
  answer: string;
}

export async function getTraces(last = 20, signal?: AbortSignal): Promise<TraceSummary[]> {
  const body = await request(`${API_V1}/metrics/traces?last=${last}`, { signal });
  const d = isRecord(body) ? body : {};
  return arr(d.traces)
    .filter(isRecord)
    .map((t) => {
      const cache = isRecord(t.cache) ? t.cache : {};
      const steps = isRecord(t.steps) ? t.steps : {};
      const status: TraceSummary["status"] = t.status === "error" ? "error" : t.status === "cancelled" ? "cancelled" : "ok";
      return {
        traceId: str(t.trace_id) ?? "",
        startedAt: num(t.started_at),
        question: str(t.question) ?? "",
        status,
        errorStage: str(t.error_stage),
        answerKind: str(t.answer_kind),
        cacheKind: cache.hit === true ? str(cache.kind) ?? "exact" : null,
        cacheSimilarity: num(cache.similarity),
        steps: Object.fromEntries(
          Object.entries(steps).flatMap(([k, v]) => (typeof v === "number" ? [[k, v] as [string, number]] : [])),
        ),
        ttftMs: num(t.ttft_ms),
        totalMs: num(t.total_ms),
        inputTokens: num(t.input_tokens) ?? 0,
        outputTokens: num(t.output_tokens) ?? 0,
        model: str(t.model),
        sql: str(t.sql),
        rowCount: num(t.row_count),
        answer: str(t.answer) ?? "",
      };
    })
    .reverse(); // la plus récente d'abord
}

export async function invalidateCache(adminToken: string): Promise<boolean> {
  const body = await request(`${API_V1}/cache/invalidate`, {
    method: "POST",
    headers: adminToken ? { "X-Admin-Token": adminToken } : {},
  });
  return isRecord(body) && body.invalidated === true;
}

// --------------------------------------------------------------------------- Santé
export interface Health {
  status: "ok" | "degraded";
  postgres: string;
  qdrant: string;
  ragLoaded: boolean;
  llmProvider: string;
}

export async function getHealth(signal?: AbortSignal): Promise<Health> {
  const body = await request(`${API_URL}/health`, { signal });
  const d = isRecord(body) ? body : {};
  return {
    status: d.status === "ok" ? "ok" : "degraded",
    postgres: str(d.postgres) ?? "?",
    qdrant: str(d.qdrant) ?? "?",
    ragLoaded: d.rag_loaded === true,
    llmProvider: str(d.llm_provider) ?? "?",
  };
}

// --------------------------------------------------------------------------- Catalogue et SQL en lecture seule
export interface CatalogColumn {
  name: string;
  type: string;
  description: string;
}
export interface CatalogTable {
  name: string;
  columns: CatalogColumn[];
}
export interface Catalog {
  schema: string;
  tables: CatalogTable[];
  rules: string[];
}

export async function getCatalog(signal?: AbortSignal): Promise<Catalog> {
  const body = await request(`${API_V1}/catalog`, { signal });
  const d = isRecord(body) ? body : {};
  return {
    schema: str(d.schema) ?? "retail",
    rules: arr(d.rules).filter((r): r is string => typeof r === "string"),
    tables: arr(d.tables)
      .filter(isRecord)
      .map((t) => ({
        name: str(t.name) ?? "?",
        columns: arr(t.columns)
          .filter(isRecord)
          .map((c) => ({ name: str(c.name) ?? "?", type: str(c.type) ?? "", description: str(c.description) ?? "" })),
      })),
  };
}

export interface SqlRows {
  sql: string;
  columns: string[];
  rows: JsonValue[][];
  rowCount: number;
}

/** POST /sql : la requête passe par le même garde-fou que le Copilote (SELECT seul, liste blanche, LIMIT). */
export async function runSql(sql: string, signal?: AbortSignal): Promise<SqlRows> {
  const body = await request(`${API_URL}/sql`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sql }),
    signal,
  });
  const d = isRecord(body) ? body : {};
  return {
    sql: str(d.sql) ?? sql,
    columns: arr(d.columns).map(String),
    rows: arr(d.rows).filter(Array.isArray) as JsonValue[][],
    rowCount: num(d.row_count) ?? 0,
  };
}

// --------------------------------------------------------------------------- Analyses (US-17, US-21)
export type TrendAxis = "article" | "couleur" | "categorie" | "famille" | "rayon" | "section" | "univers" | "motif" | "canal";
export type TrendGranularity = "jour" | "semaine" | "mois" | "trimestre" | "28j";

export interface TrendRow {
  rank: number;
  label: string;
  unitsBefore: number;
  unitsAfter: number;
  growthPct: number | null;
  shareAfterPct: number | null;
}

export interface Trends {
  axis: string;
  direction: "hausse" | "baisse";
  previous: { start: string; end: string } | null;
  recent: { start: string; end: string } | null;
  marketGrowthPct: number | null;
  totalBefore: number;
  totalAfter: number;
  rows: TrendRow[];
  sql: string;
}

export async function getTrends(
  params: { axis: TrendAxis; granularity: TrendGranularity; direction: "hausse" | "baisse"; topN?: number },
  signal?: AbortSignal,
): Promise<Trends> {
  const q = new URLSearchParams({
    axis: params.axis,
    granularity: params.granularity,
    direction: params.direction,
    top_n: String(params.topN ?? 8),
  });
  const body = await request(`${API_V1}/trends?${q.toString()}`, { signal });
  const d = isRecord(body) ? body : {};
  return {
    axis: str(d.axis) ?? params.axis,
    direction: d.direction === "baisse" ? "baisse" : "hausse",
    previous: period(d.previous),
    recent: period(d.recent),
    marketGrowthPct: num(d.market_growth_pct),
    totalBefore: num(d.total_before) ?? 0,
    totalAfter: num(d.total_after) ?? 0,
    sql: str(d.sql) ?? "",
    rows: arr(d.rows)
      .filter(isRecord)
      .map((r) => ({
        rank: num(r.rank) ?? 0,
        label: str(r.label) ?? "?",
        unitsBefore: num(r.units_before) ?? 0,
        unitsAfter: num(r.units_after) ?? 0,
        growthPct: num(r.growth_pct),
        shareAfterPct: num(r.share_after_pct),
      })),
  };
}

export interface ForecastPoint {
  date: string;
  units: number;
}
export interface Forecast {
  scope: string;
  referenceDate: string;
  horizonDays: number;
  history: ForecastPoint[];
  forecast: ForecastPoint[];
  last7dUnits: number | null;
  forecastTotal: number | null;
  backtestMae: Record<string, number> | null;
  method: string;
}

const points = (v: unknown): ForecastPoint[] =>
  arr(v)
    .filter(isRecord)
    .flatMap((p) => (typeof p.date === "string" && typeof p.units === "number" ? [{ date: p.date, units: p.units }] : []));

export async function getForecast(
  params: { horizon: number; axis?: "categorie" | "couleur"; value?: string },
  signal?: AbortSignal,
): Promise<Forecast> {
  const q = new URLSearchParams({ horizon: String(params.horizon) });
  if (params.axis && params.value) {
    q.set("axis", params.axis);
    q.set("value", params.value);
  }
  const body = await request(`${API_V1}/forecast?${q.toString()}`, { signal });
  const d = isRecord(body) ? body : {};
  const mae = isRecord(d.backtest_mae)
    ? Object.fromEntries(Object.entries(d.backtest_mae).flatMap(([k, v]) => (typeof v === "number" ? [[k, v]] : [])))
    : null;
  return {
    scope: str(d.scope) ?? "",
    referenceDate: str(d.reference_date) ?? "",
    horizonDays: num(d.horizon_days) ?? params.horizon,
    history: points(d.history),
    forecast: points(d.forecast),
    last7dUnits: num(d.last_7d_units),
    forecastTotal: num(d.forecast_total),
    backtestMae: mae,
    method: str(d.method) ?? "",
  };
}
