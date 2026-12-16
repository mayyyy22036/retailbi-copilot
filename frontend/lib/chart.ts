import type { JsonValue } from "./types";

/**
 * Choisit automatiquement un graphique pour le résultat d'une requête SQL (ou aucun).
 * - une colonne de temps + une mesure  -> courbe (évolution)
 * - une colonne de catégorie + une mesure -> barres horizontales (comparaison), triées
 * - sinon -> pas de graphique (le tableau suffit)
 */

export interface ChartPoint {
  label: string;
  value: number;
}

export interface ChartSpec {
  kind: "bar" | "line";
  xColumn: string;
  measures: string[];
  /** Points par mesure, dans l'ordre d'affichage. */
  series: Record<string, ChartPoint[]>;
  truncated: boolean;
}

const TIME_NAME = /(^|_)(date|full_date|week|semaine|week_start_date|month|mois|year|annee|iso_week|iso_year|jour|day|periode|period|date_key)($|_)/i;
const TIME_VALUE = /^\d{4}-\d{2}(-\d{2})?/;
const ID_NAME = /(^|_)(id|key|code|seed)$/i;
export const MAX_BARS = 15;
const MAX_POINTS = 120;

const isNumber = (v: JsonValue | undefined): v is number => typeof v === "number" && Number.isFinite(v);

function columnValues(rows: JsonValue[][], index: number): (JsonValue | undefined)[] {
  return rows.map((r) => r[index]);
}

export function inferChart(columns: string[], rows: JsonValue[][]): ChartSpec | null {
  if (rows.length < 2 || columns.length < 2) return null;

  const numericCols = columns.filter((_, i) => columnValues(rows, i).every((v) => v === null || isNumber(v)));
  const timeCols = columns.filter((c, i) => {
    const vals = columnValues(rows, i).filter((v) => v !== null);
    return TIME_NAME.test(c) || (vals.length > 0 && vals.every((v) => typeof v === "string" && TIME_VALUE.test(v)));
  });
  const measures = numericCols.filter((c) => !timeCols.includes(c) && !ID_NAME.test(c));
  if (measures.length === 0) return null;

  const textCols = columns.filter((c) => !numericCols.includes(c) && !timeCols.includes(c));
  const time = timeCols.find((c) => !measures.includes(c));
  const xColumn = time ?? textCols[0] ?? numericCols.find((c) => ID_NAME.test(c));
  if (!xColumn) return null;
  const kind: ChartSpec["kind"] = time ? "line" : "bar";
  // plusieurs catégories ET une date (ex. couleur x semaine) : trop de séries pour un graphique lisible
  if (kind === "line" && textCols.length > 0) return null;

  // Plusieurs colonnes de temps (ex. iso_year + iso_week) : étiquette combinée « 2020-S37 », triable.
  const xIdx = kind === "line" ? timeCols.map((c) => columns.indexOf(c)) : [columns.indexOf(xColumn)];
  const labelOf = (r: JsonValue[]): string =>
    xIdx
      .map((i) => {
        const v = r[i];
        if (v === null || v === undefined) return "∅";
        return /week|semaine/i.test(columns[i] ?? "") && typeof v === "number" ? `S${String(v).padStart(2, "0")}` : String(v);
      })
      .join("-");
  const series: Record<string, ChartPoint[]> = {};
  for (const m of measures) {
    const mi = columns.indexOf(m);
    let points = rows
      .map((r) => ({ label: labelOf(r), value: r[mi] }))
      .filter((p): p is ChartPoint => isNumber(p.value));
    if (kind === "line") {
      points = points.sort((a, b) => (a.label < b.label ? -1 : a.label > b.label ? 1 : 0)).slice(-MAX_POINTS);
    } else {
      points = points.sort((a, b) => b.value - a.value).slice(0, MAX_BARS);
    }
    series[m] = points;
  }
  const first = series[measures[0] ?? ""] ?? [];
  if (first.length < 2) return null;
  return { kind, xColumn: kind === "line" ? timeCols.join(" + ") : xColumn, measures, series, truncated: rows.length > (kind === "bar" ? MAX_BARS : MAX_POINTS) };
}
