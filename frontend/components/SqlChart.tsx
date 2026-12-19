"use client";

/**
 * Graphique automatique du résultat SQL : une mesure à la fois ; une courbe par segment (avec légende) quand le
 * résultat croise le temps et un axe (ex. couleur x mois).
 * Barres horizontales triées pour comparer des catégories ; courbe pour une évolution dans le temps.
 * Le tableau de la requête reste la vue détaillée (accessibilité, valeurs exactes).
 */

import { memo, useMemo, useState } from "react";

import { inferChart, type ChartLine, type ChartPoint } from "@/lib/chart";
import { cn } from "@/lib/cn";
import type { JsonValue } from "@/lib/types";

const fmt = (v: number) => v.toLocaleString("fr-FR", { maximumFractionDigits: 2 });

function Bars({ points, measure }: { points: ChartPoint[]; measure: string }) {
  const max = Math.max(...points.map((p) => p.value), 0);
  const min = Math.min(...points.map((p) => p.value), 0);
  const span = max - min || 1;
  return (
    <ul className="space-y-1" aria-label={`${measure} par catégorie`}>
      {points.map((p) => (
        <li
          key={p.label}
          className="group grid grid-cols-[minmax(0,9rem)_1fr_5.5rem] items-center gap-2 text-xs"
          title={`${p.label} : ${fmt(p.value)} ${measure}`}
        >
          <span className="truncate text-slate-700">{p.label}</span>
          <span className="relative h-3 rounded-r bg-slate-100">
            <span
              className="absolute inset-y-0 left-0 rounded-r bg-blue-500 transition group-hover:bg-blue-600"
              style={{ width: `${Math.max(1, ((p.value - min) / span) * 100)}%` }}
            />
          </span>
          <span className="text-right font-mono text-slate-700">{fmt(p.value)}</span>
        </li>
      ))}
    </ul>
  );
}

const PALETTE = ["#2563eb", "#0d9488", "#d97706", "#7c3aed", "#db2777", "#0891b2", "#65a30d", "#dc2626"];
const OTHER_COLOR = "#94a3b8";

function Line({ lines, measure }: { lines: ChartLine[]; measure: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 640;
  const H = 180;
  const pad = { l: 8, r: 8, t: 10, b: 10 };
  // axe des x commun à toutes les courbes (toutes les périodes, triées)
  const xs = [...new Set(lines.flatMap((l) => l.points.map((p) => p.label)))].sort();
  const pos = new Map(xs.map((label, i) => [label, i]));
  const values = lines.flatMap((l) => l.points.map((p) => p.value));
  const max = Math.max(...values);
  const min = Math.min(...values, 0);
  const span = max - min || 1;
  const x = (i: number) => pad.l + (i / Math.max(1, xs.length - 1)) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - (v - min) / span) * (H - pad.t - pad.b);
  const color = (l: ChartLine, i: number) => (l.name === "Autres" ? OTHER_COLOR : PALETTE[i % PALETTE.length]);
  const hoverLabel = hover !== null ? xs[hover] : undefined;
  const multi = lines.length > 1;

  return (
    <div className="relative">
      <div className="mb-1 flex justify-between gap-2 font-mono text-[10px] text-slate-500">
        <span>max {fmt(max)}</span>
        {hoverLabel ? (
          <span className="truncate font-semibold text-slate-800">
            {hoverLabel} :{" "}
            {lines
              .map((l) => {
                const p = l.points.find((q) => q.label === hoverLabel);
                return p ? `${multi ? `${l.name} ` : ""}${fmt(p.value)}` : null;
              })
              .filter(Boolean)
              .join(" · ")}{" "}
            {multi ? "" : measure}
          </span>
        ) : (
          <span>survolez la courbe</span>
        )}
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="h-44 w-full"
        role="img"
        aria-label={`${measure} de ${xs[0]} à ${xs[xs.length - 1]}`}
        onMouseLeave={() => setHover(null)}
        onMouseMove={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          const rel = (e.clientX - r.left) / r.width;
          setHover(Math.min(xs.length - 1, Math.max(0, Math.round(rel * (xs.length - 1)))));
        }}
      >
        <line x1={pad.l} x2={W - pad.r} y1={y(min)} y2={y(min)} className="stroke-slate-200" strokeWidth={1} />
        {lines.map((l, li) => (
          <path
            key={l.name}
            d={l.points
              .map((p, i) => `${i ? "L" : "M"}${x(pos.get(p.label) ?? 0).toFixed(1)},${y(p.value).toFixed(1)}`)
              .join(" ")}
            fill="none"
            stroke={color(l, li)}
            strokeWidth={multi ? 1.6 : 2}
            strokeLinejoin="round"
            strokeLinecap="round"
          />
        ))}
        {hover !== null && (
          <line x1={x(hover)} x2={x(hover)} y1={pad.t} y2={H - pad.b} className="stroke-slate-300" strokeDasharray="3 3" />
        )}
        {hoverLabel &&
          lines.map((l, li) => {
            const p = l.points.find((q) => q.label === hoverLabel);
            return p ? (
              <circle key={l.name} cx={x(hover ?? 0)} cy={y(p.value)} r={3.5} fill={color(l, li)} stroke="white" strokeWidth={1.5} />
            ) : null;
          })}
      </svg>
      <div className="flex justify-between font-mono text-[10px] text-slate-500">
        <span>{xs[0]}</span>
        <span>{xs[xs.length - 1]}</span>
      </div>
      {multi && (
        <ul className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-slate-600" aria-label="Légende">
          {lines.map((l, li) => (
            <li key={l.name} className="inline-flex items-center gap-1">
              <span className="inline-block h-2 w-3 rounded-sm" style={{ backgroundColor: color(l, li) }} aria-hidden />
              {l.name}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

interface SqlChartProps {
  columns: string[];
  rows: JsonValue[][];
  synthetic?: boolean;
  /** Libellés métier des colonnes (« units » -> « Articles vendus »). */
  labels?: Record<string, string>;
}

export const SqlChart = memo(function SqlChart({ columns, rows, synthetic = false, labels = {} }: SqlChartProps) {
  const spec = useMemo(() => inferChart(columns, rows), [columns, rows]);
  const [measure, setMeasure] = useState<string | null>(null);
  if (!spec) return null;
  const current = measure && spec.measures.includes(measure) ? measure : spec.measures[0] ?? "";
  const points = spec.series[current] ?? [];
  const lines: ChartLine[] = spec.lines?.[current] ?? [{ name: labels[current] ?? current, points }];
  const label = (c: string) => labels[c] ?? c;

  return (
    <figure className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <figcaption className="text-xs font-semibold text-slate-700">
          {label(current)}{" "}
          {spec.kind === "line"
            ? spec.segmentColumn
              ? `par ${label(spec.segmentColumn).toLowerCase()}, dans le temps`
              : "dans le temps"
            : `par ${label(spec.xColumn).toLowerCase()}`}
          {synthetic && <span className="ml-2 font-normal text-amber-700">(stock synthétique)</span>}
        </figcaption>
        {spec.measures.length > 1 && (
          <div className="flex gap-1" role="group" aria-label="Mesure affichée">
            {spec.measures.map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setMeasure(m)}
                aria-pressed={m === current}
                className={cn(
                  "rounded-md border px-2 py-0.5 text-[11px] font-medium transition",
                  m === current ? "border-blue-300 bg-blue-50 text-blue-800" : "border-slate-200 text-slate-600 hover:bg-slate-50",
                )}
              >
                {label(m)}
              </button>
            ))}
          </div>
        )}
      </div>
      {spec.kind === "bar" ? (
        <Bars points={points} measure={label(current)} />
      ) : (
        <Line lines={lines} measure={label(current)} />
      )}
      {spec.truncated && (
        <p className="text-[10px] text-slate-500">
          {spec.kind === "bar"
            ? `${points.length} plus grandes valeurs affichées`
            : spec.lines
              ? `${lines.length} courbes principales affichées`
              : `${points.length} derniers points affichés`}{" "}
          ;
          détail complet dans le tableau.
        </p>
      )}
    </figure>
  );
});
