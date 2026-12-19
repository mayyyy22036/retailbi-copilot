import type { JsonValue } from "./types";

/**
 * Choisit automatiquement un graphique pour le résultat d'une requête SQL (ou aucun).
 * - une colonne de temps + une mesure               -> courbe (évolution)
 * - une colonne de temps + un segment + une mesure  -> plusieurs courbes, une par segment (ex. couleur x mois)
 * - une colonne de catégorie + une mesure           -> barres horizontales (comparaison), triées
 * - sinon -> pas de graphique (le tableau suffit)
 */

export interface ChartPoint {
  label: string;
  value: number;
}

export interface ChartLine {
  name: string;
  points: ChartPoint[];
}

export interface ChartSpec {
  kind: "bar" | "line";
  xColumn: string;
  measures: string[];
  /** Points par mesure, dans l'ordre d'affichage (une seule courbe ou des barres). */
  series: Record<string, ChartPoint[]>;
  /** Plusieurs courbes par mesure (format long période x segment), sinon absent. */
  lines?: Record<string, ChartLine[]>;
  /** Colonne du segment (ex. colour_group_name) quand il y a plusieurs courbes. */
  segmentColumn?: string;
  truncated: boolean;
}

const TIME_NAME =
  /(^|_)(date|full_date|week|semaine|week_start_date|month|mois|year|annee|année|iso_week|iso_year|jour|day|periode|period|date_key|trimestre|quarter)($|_)/i;
const TIME_VALUE = /^\d{4}-(\d{2}|T[1-4])(-\d{2})?$/;
const ID_NAME = /(^|_)(id|key|code|seed)$/i;
export const MAX_BARS = 15;
export const MAX_POINTS = 800;
export const MAX_LINES = 8;

const isNumber = (v: JsonValue | undefined): v is number => typeof v === "number" && Number.isFinite(v);

function columnValues(rows: JsonValue[][], index: number): (JsonValue | undefined)[] {
  return rows.map((r) => r[index]);
}

const byLabel = (a: ChartPoint, b: ChartPoint) => (a.label < b.label ? -1 : a.label > b.label ? 1 : 0);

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
  if (kind === "line" && textCols.length > 1) return null; // deux segments et une date : le tableau suffit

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

  // Format long (période, segment, mesure) : une courbe par segment, les plus gros d'abord, « Autres » en dernier.
  if (kind === "line" && textCols.length === 1) {
    const segmentColumn = textCols[0] as string;
    const si = columns.indexOf(segmentColumn);
    const lines: Record<string, ChartLine[]> = {};
    const series: Record<string, ChartPoint[]> = {};
    const total = (pts: ChartPoint[]) => pts.reduce((s, p) => s + p.value, 0);
    for (const m of measures) {
      const mi = columns.indexOf(m);
      const groups = new Map<string, ChartPoint[]>();
      for (const r of rows) {
        const v = r[mi];
        if (!isNumber(v)) continue;
        const name = String(r[si] ?? "∅");
        const list = groups.get(name) ?? [];
        list.push({ label: labelOf(r), value: v });
        groups.set(name, list);
      }
      lines[m] = [...groups.entries()]
        .map(([name, pts]) => ({ name, points: pts.sort(byLabel).slice(-MAX_POINTS) }))
        .sort((a, b) => (a.name === "Autres" ? 1 : b.name === "Autres" ? -1 : total(b.points) - total(a.points)))
        .slice(0, MAX_LINES);
      series[m] = lines[m]?.[0]?.points ?? [];
    }
    const first = lines[measures[0] ?? ""] ?? [];
    if (first.length === 0 || (first[0]?.points.length ?? 0) < 2) return null;
    const periods = new Set(rows.map(labelOf)).size;
    const segments = new Set(rows.map((r) => String(r[si]))).size;
    return {
      kind,
      xColumn: timeCols.join(" + "),
      measures,
      series,
      lines,
      segmentColumn,
      truncated: periods > MAX_POINTS || segments > first.length,
    };
  }

  const series: Record<string, ChartPoint[]> = {};
  for (const m of measures) {
    const mi = columns.indexOf(m);
    let points = rows
      .map((r) => ({ label: labelOf(r), value: r[mi] }))
      .filter((p): p is ChartPoint => isNumber(p.value));
    if (kind === "line") {
      points = points.sort(byLabel).slice(-MAX_POINTS);
    } else {
      points = points.sort((a, b) => b.value - a.value).slice(0, MAX_BARS);
    }
    series[m] = points;
  }
  const first = series[measures[0] ?? ""] ?? [];
  if (first.length < 2) return null;
  return {
    kind,
    xColumn: kind === "line" ? timeCols.join(" + ") : xColumn,
    measures,
    series,
    truncated: rows.length > (kind === "bar" ? MAX_BARS : MAX_POINTS),
  };
}
