/**
 * Client des analyses avancées (US-16 alertes de rupture). Route : GET /api/v1/alerts.
 * Les réponses JSON sont validées à l'exécution (unknown -> types) : un champ manquant n'est jamais affiché faux.
 */

import { API_URL } from "./config";

export type AlertLevel = "rupture" | "critique" | "alerte";

export interface StockAlert {
  article_id: number;
  name: string;
  category: string;
  colour: string;
  level: AlertLevel;
  stock_estimated: number;
  forecast_daily: number;
  coverage_days: number;
  stockout_date: string;
  synthetic: boolean;
}

export interface AlertsResponse {
  reference_date: string;
  threshold_days: number;
  tracked_articles: number;
  alert_count: number;
  synthetic_stock: boolean;
  alerts: StockAlert[];
}

const LEVELS: readonly AlertLevel[] = ["rupture", "critique", "alerte"];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function toAlert(value: unknown): StockAlert | null {
  if (!isRecord(value)) return null;
  const level = LEVELS.find((l) => l === value.level);
  if (typeof value.article_id !== "number" || typeof value.name !== "string" || !level) return null;
  return {
    article_id: value.article_id,
    name: value.name,
    category: typeof value.category === "string" ? value.category : "",
    colour: typeof value.colour === "string" ? value.colour : "",
    level,
    stock_estimated: Number(value.stock_estimated ?? 0),
    forecast_daily: Number(value.forecast_daily ?? 0),
    coverage_days: Number(value.coverage_days ?? 0),
    stockout_date: typeof value.stockout_date === "string" ? value.stockout_date : "",
    synthetic: value.synthetic !== false,
  };
}

export function parseAlerts(data: unknown): AlertsResponse | null {
  if (!isRecord(data) || !Array.isArray(data.alerts)) return null;
  return {
    reference_date: String(data.reference_date ?? ""),
    threshold_days: Number(data.threshold_days ?? 7),
    tracked_articles: Number(data.tracked_articles ?? 0),
    alert_count: Number(data.alert_count ?? data.alerts.length),
    synthetic_stock: data.synthetic_stock !== false,
    alerts: data.alerts.map(toAlert).filter((a): a is StockAlert => a !== null),
  };
}

export async function fetchAlerts(thresholdDays: number, limit = 20, signal?: AbortSignal): Promise<AlertsResponse> {
  const url = `${API_URL}/api/v1/alerts?threshold_days=${thresholdDays}&limit=${limit}`;
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const parsed = parseAlerts(await response.json());
  if (!parsed) throw new Error("Réponse d'alertes illisible");
  return parsed;
}

/** Question envoyée au chat quand on clique « Expliquer » (reconnue par l'API, réponse US-22). */
export function explainPrompt(alert: StockAlert): string {
  return `Pourquoi l'article ${alert.article_id} (${alert.name}) est-il en alerte ?`;
}

const nf1 = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });
export const formatDays = (days: number): string => `${nf1.format(days)} j`;
export const formatDaily = (units: number): string => `${nf1.format(units)}/j`;
