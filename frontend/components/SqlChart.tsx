"use client";

/**
 * Graphique automatique du résultat SQL (une seule mesure affichée, une seule couleur : pas de légende nécessaire).
 * Barres horizontales triées pour comparer des catégories ; courbe pour une évolution dans le temps.
 * Le tableau de la requête reste la vue détaillée (accessibilité, valeurs exactes).
 */

import { memo, useMemo, useState } from "react";

import { inferChart, type ChartPoint } from "@/lib/chart";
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

function Line({ points, measure }: { points: ChartPoint[]; measure: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 640;
  const H = 180;
  const pad = { l: 8, r: 8, t: 10, b: 10 };
  const values = points.map((p) => p.value);
  const max = Math.max(...values);
  const min = Math.min(...values, 0);
  const span = max - min || 1;
  const x = (i: number) => pad.l + (i / Math.max(1, points.length - 1)) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - (v - min) / span) * (H - pad.t - pad.b);
  const path = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join(" ");
  const h = hover !== null ? points[hover] : undefined;

  return (
    <div className="relative">
      <div className="mb-1 flex justify-between font-mono text-[10px] text-slate-500">
        <span>max {fmt(max)}</span>
        {h ? (
          <span className="font-semibold text-slate-800">
            {h.label} : {fmt(h.value)} {measure}
          </span>
        ) : (
          <span>survolez la courbe</span>
        )}
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="h-44 w-full"
        role="img"
        aria-label={`${measure} de ${points[0]?.label} à ${points[points.length - 1]?.label}`}
        onMouseLeave={() => setHover(null)}
        onMouseMove={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          const rel = (e.clientX - r.left) / r.width;
          setHover(Math.min(points.length - 1, Math.max(0, Math.round(rel * (points.length - 1)))));
        }}
      >
        <line x1={pad.l} x2={W - pad.r} y1={y(min)} y2={y(min)} className="stroke-slate-200" strokeWidth={1} />
        <path d={path} fill="none" className="stroke-blue-600" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {h && hover !== null && (
          <>
            <line x1={x(hover)} x2={x(hover)} y1={pad.t} y2={H - pad.b} className="stroke-slate-300" strokeDasharray="3 3" />
            <circle cx={x(hover)} cy={y(h.value)} r={4.5} className="fill-blue-600 stroke-white" strokeWidth={2} />
          </>
        )}
      </svg>
      <div className="flex justify-between font-mono text-[10px] text-slate-500">
        <span>{points[0]?.label}</span>
        <span>{points[points.length - 1]?.label}</span>
      </div>
    </div>
  );
}

interface SqlChartProps {
  columns: string[];
  rows: JsonValue[][];
  synthetic?: boolean;
}

export const SqlChart = memo(function SqlChart({ columns, rows, synthetic = false }: SqlChartProps) {
  const spec = useMemo(() => inferChart(columns, rows), [columns, rows]);
  const [measure, setMeasure] = useState<string | null>(null);
  if (!spec) return null;
  const current = measure && spec.measures.includes(measure) ? measure : spec.measures[0] ?? "";
  const points = spec.series[current] ?? [];

  return (
    <figure className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <figcaption className="text-xs font-semibold text-slate-700">
          {current} {spec.kind === "line" ? "dans le temps" : `par ${spec.xColumn}`}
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
                {m}
              </button>
            ))}
          </div>
        )}
      </div>
      {spec.kind === "bar" ? <Bars points={points} measure={current} /> : <Line points={points} measure={current} />}
      {spec.truncated && (
        <p className="text-[10px] text-slate-500">
          {spec.kind === "bar" ? `${points.length} plus grandes valeurs affichées` : `${points.length} derniers points affichés`} ;
          détail complet dans le tableau.
        </p>
      )}
    </figure>
  );
});
