/**
 * Rapport du Copilote : points clés et relances déduits du RÉSULTAT SQL réellement reçu (aucun chiffre inventé),
 * export CSV du tableau. Les textes sont en langage métier (libellés des colonnes, jamais leurs noms SQL).
 */

import { inferChart } from "./chart";
import type { ChatMessage, JsonValue, SqlResult } from "./types";

export interface Finding {
  value: string;
  text: string;
}

const nf = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });
const nf0 = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 0 });

function fmtValue(v: number): string {
  const abs = Math.abs(v);
  if (abs >= 1_000_000) return `${nf.format(v / 1_000_000)} M`;
  if (abs >= 10_000) return `${nf.format(v / 1_000)} k`;
  if (abs >= 100) return nf0.format(v);
  return v.toLocaleString("fr-FR", { maximumFractionDigits: abs < 1 ? 4 : 2 });
}

const lower = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);

/** Jusqu'à 3 points clés calculés sur les lignes reçues ; [] si le résultat ne s'y prête pas. */
export function deriveFindings(result: SqlResult): Finding[] {
  const { columns, rows, labels = {} } = result;
  if (rows.length === 0) return [];
  const spec = inferChart(columns, rows);
  const label = (c: string) => labels[c] ?? c;
  const partial = result.truncated ? " (lignes reçues)" : "";

  if (!spec) {
    if (rows.length === 1) {
      // Une seule ligne : chaque mesure est un chiffre clé.
      const first = rows[0] ?? [];
      return columns
        .map((c, i) => ({ c, v: first[i] }))
        .filter((x): x is { c: string; v: number } => typeof x.v === "number")
        .slice(0, 3)
        .map((x) => ({ value: fmtValue(x.v), text: label(x.c) }));
    }
    return [{ value: nf0.format(result.rowCount), text: "lignes renvoyées par la requête" }];
  }

  const measure = spec.measures[0];
  if (!measure) return [];
  const mLabel = lower(label(measure));

  if (spec.kind === "bar") {
    const points = spec.series[measure] ?? [];
    const top = points[0];
    if (!top) return [];
    const total = points.reduce((s, p) => s + p.value, 0);
    const out: Finding[] = [{ value: top.label, text: `arrive en tête : ${fmtValue(top.value)} en ${mLabel}` }];
    if (total > 0 && points.every((p) => p.value >= 0) && points.length > 1) {
      const scope = rows.length > points.length || result.truncated ? ` (${points.length} premiers éléments seulement)` : ` des ${points.length} éléments comparés`;
      out.push({ value: `${nf.format((top.value / total) * 100)} %`, text: `du total${scope}` });
      const top3 = points.slice(0, 3).reduce((s, p) => s + p.value, 0);
      if (points.length > 3) out.push({ value: `${nf.format((top3 / total) * 100)} %`, text: "réalisés par les 3 premiers" });
      else {
        const last = points[points.length - 1];
        if (last && last.value > 0) out.push({ value: `× ${nf.format(top.value / last.value)}`, text: `écart entre le premier et ${last.label}` });
      }
    }
    return out.slice(0, 3);
  }

  // Courbe : variation début -> fin, pic, nombre de périodes.
  if (spec.lines && spec.lines[measure]) {
    const lines = spec.lines[measure] ?? [];
    const totals = lines.map((l) => ({ name: l.name, sum: l.points.reduce((s, p) => s + p.value, 0) })).sort((a, b) => b.sum - a.sum);
    const lead = totals[0];
    const out: Finding[] = [{ value: nf0.format(lines.length), text: `séries comparées sur la période${partial}` }];
    if (lead) out.push({ value: lead.name, text: `le plus élevé en ${mLabel} sur l'ensemble de la période` });
    return out;
  }
  const points = spec.series[measure] ?? [];
  const first = points[0];
  const last = points[points.length - 1];
  if (!first || !last || points.length < 2) return [];
  const peak = points.reduce((a, b) => (b.value > a.value ? b : a));
  const out: Finding[] = [];
  if (first.value !== 0) {
    const change = ((last.value - first.value) / Math.abs(first.value)) * 100;
    out.push({
      value: `${change > 0 ? "+" : ""}${nf.format(change)} %`,
      text: `de ${first.label} à ${last.label} (${mLabel})`,
    });
  }
  out.push({ value: peak.label, text: `point le plus haut : ${fmtValue(peak.value)}` });
  out.push({ value: nf0.format(points.length), text: `périodes analysées${partial}` });
  return out;
}

/** Relances proposées sous le rapport : formulées comme une question naturelle, envoyées telles quelles. */
export function suggestFollowUps(message: ChatMessage): string[] {
  if (message.status !== "done") return [];
  const r = message.sqlResult;
  if (!r || message.answerKind !== "sql") {
    return ["Peux-tu me donner les chiffres correspondants ?", "Quelles données sont disponibles pour l'analyser ?"];
  }
  const spec = inferChart(r.columns, r.rows);
  const out: string[] = [];
  if (spec?.kind === "bar") {
    out.push("Et comment cela évolue mois par mois ?", "Même analyse en nombre d'articles vendus");
  } else if (spec?.kind === "line") {
    out.push("Quelles catégories expliquent cette évolution ?", "Même analyse par semaine");
  } else {
    out.push("Peux-tu détailler par catégorie ?");
  }
  out.push("Compare le canal 1 et le canal 2");
  return out.slice(0, 3);
}

function csvCell(v: JsonValue): string {
  if (v === null) return "";
  const s = typeof v === "object" ? JSON.stringify(v) : String(v);
  return /[";\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/** CSV au format Excel français (séparateur ;) avec les libellés métier en en-tête. */
export function toCsv(result: SqlResult): string {
  const head = result.columns.map((c) => csvCell(result.labels?.[c] ?? c)).join(";");
  const body = result.rows.map((r) => r.map(csvCell).join(";"));
  return [head, ...body].join("\r\n");
}

export function downloadText(content: string, fileName: string, type = "text/csv;charset=utf-8"): void {
  const blob = new Blob(["\uFEFF", content], { type });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  a.click();
  URL.revokeObjectURL(url);
}
