"use client";

/**
 * Courbes temporelles du design system : une ou plusieurs séries sur un axe des x commun, grille discrète,
 * réticule + infobulle au survol (souris ou clavier), points de périodes incomplètes signalés.
 * Une seule échelle verticale (jamais deux axes).
 */

import { memo, useMemo, useState, type KeyboardEvent } from "react";

import { cn } from "@/lib/cn";

export interface LineSeries {
  name: string;
  color: string;
  /** Valeurs alignées sur `x` (null = trou). */
  values: (number | null)[];
  dashed?: boolean;
  area?: boolean;
}

interface LineChartProps {
  x: string[];
  series: LineSeries[];
  height?: number;
  formatX?: (x: string) => string;
  formatY?: (v: number) => string;
  /** Indices des points à signaler (période incomplète, prévision...). */
  flagged?: Set<number>;
  flagLabel?: string;
  /** Début d'une zone grisée (ex. prévision) : index sur x. */
  shadeFrom?: number;
  shadeLabel?: string;
  ariaLabel: string;
  className?: string;
}

const W = 1000;

function niceMax(v: number): number {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  const n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
}

export const LineChart = memo(function LineChart({
  x,
  series,
  height = 240,
  formatX = (v) => v,
  formatY = (v) => v.toLocaleString("fr-FR"),
  flagged,
  flagLabel = "période incomplète",
  shadeFrom,
  shadeLabel,
  ariaLabel,
  className,
}: LineChartProps) {
  const [hover, setHover] = useState<number | null>(null);
  const n = x.length;

  const { max, min, paths } = useMemo(() => {
    const all = series.flatMap((s) => s.values.filter((v): v is number => v !== null));
    const rawMax = Math.max(0, ...all);
    const rawMin = Math.min(0, ...all);
    const top = niceMax(rawMax);
    const bottom = rawMin < 0 ? -niceMax(-rawMin) : 0;
    const X = (i: number) => (n <= 1 ? W / 2 : (i / (n - 1)) * W);
    const Y = (v: number) => height - ((v - bottom) / (top - bottom || 1)) * height;
    const built = series.map((s) => {
      let d = "";
      let open = false;
      s.values.forEach((v, i) => {
        if (v === null) {
          open = false;
          return;
        }
        d += `${open ? "L" : "M"}${X(i).toFixed(1)} ${Y(v).toFixed(1)} `;
        open = true;
      });
      const firstIdx = s.values.findIndex((v) => v !== null);
      let lastIdx = -1;
      s.values.forEach((v, i) => {
        if (v !== null) lastIdx = i;
      });
      const area = s.area && firstIdx >= 0 ? `${d}L${X(lastIdx).toFixed(1)} ${height} L${X(firstIdx).toFixed(1)} ${height} Z` : null;
      return { d, area };
    });
    return { max: top, min: bottom, paths: built };
  }, [series, n, height]);

  const ticks = [0, 0.25, 0.5, 0.75, 1].map((t) => min + (max - min) * (1 - t));
  const xTickIdx = n <= 1 ? [0] : Array.from(new Set(Array.from({ length: 6 }, (_, k) => Math.round((k * (n - 1)) / 5))));
  const yPx = (v: number) => height - ((v - min) / (max - min || 1)) * height;
  const pct = (i: number) => (n <= 1 ? 50 : (i / (n - 1)) * 100);

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "ArrowRight") setHover((h) => Math.min(n - 1, (h ?? -1) + 1));
    if (e.key === "ArrowLeft") setHover((h) => Math.max(0, (h ?? n) - 1));
    if (e.key === "Escape") setHover(null);
  };

  return (
    <div className={cn("relative pl-14", className)}>
      <div className="relative" style={{ height }}>
        {ticks.map((t, i) => (
          <div key={i} className="pointer-events-none absolute -left-14 right-0 flex items-center gap-2" style={{ top: yPx(t) - 7 }}>
            <span className="num w-12 whitespace-nowrap text-right text-[11px] text-mute">{formatY(t)}</span>
            <span className="h-px flex-1 bg-line-soft" />
          </div>
        ))}
        {shadeFrom !== undefined && shadeFrom < n && (
          <div
            className="pointer-events-none absolute inset-y-0 right-0 border-l border-dashed border-ai-line bg-[rgba(139,116,240,.06)]"
            style={{ left: `${pct(shadeFrom)}%` }}
          >
            {shadeLabel && <span className="absolute left-1.5 top-1 text-[10.5px] text-[#CBBEFF]">{shadeLabel}</span>}
          </div>
        )}
        <svg viewBox={`0 0 ${W} ${height}`} preserveAspectRatio="none" className="absolute inset-0 h-full w-full overflow-visible" aria-hidden>
          <defs>
            {series.map((s, i) => (
              <linearGradient key={s.name} id={`area-${i}`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0" stopColor={s.color} stopOpacity=".2" />
                <stop offset="1" stopColor={s.color} stopOpacity="0" />
              </linearGradient>
            ))}
          </defs>
          {paths.map((p, i) => p.area && <path key={`a${i}`} d={p.area} fill={`url(#area-${i})`} />)}
          {paths.map((p, i) => {
            const s = series[i];
            if (!s) return null;
            return (
              <path
                key={s.name}
                d={p.d}
                fill="none"
                stroke={s.color}
                strokeWidth={s.dashed ? 1.5 : 2}
                strokeDasharray={s.dashed ? "4 4" : undefined}
                strokeLinejoin="round"
                vectorEffect="non-scaling-stroke"
              />
            );
          })}
        </svg>
        {flagged &&
          [...flagged].map((i) => {
            const v = series[0]?.values[i];
            if (v === null || v === undefined) return null;
            return (
              <span
                key={i}
                title={flagLabel}
                className="pointer-events-none absolute h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-warn bg-panel"
                style={{ left: `${pct(i)}%`, top: yPx(v) }}
              />
            );
          })}
        {hover !== null && x[hover] !== undefined && (
          <>
            <div className="pointer-events-none absolute inset-y-0 w-px bg-[#2B3A5A]" style={{ left: `${pct(hover)}%` }} />
            {series.map((s) => {
              const v = s.values[hover];
              return v === null || v === undefined ? null : (
                <span
                  key={s.name}
                  className="pointer-events-none absolute h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-panel"
                  style={{ left: `${pct(hover)}%`, top: yPx(v), background: s.color }}
                />
              );
            })}
            <div
              className="num pointer-events-none absolute top-2 z-10 flex min-w-[170px] flex-col gap-1.5 rounded-lg border border-[#26334F] bg-[#121B2E] px-3 py-2.5 text-xs shadow-pop"
              style={{
                left: `${pct(hover)}%`,
                transform: pct(hover) > 65 ? "translateX(calc(-100% - 12px))" : "translateX(12px)",
              }}
            >
              <span className="text-fg-3">{formatX(x[hover] ?? "")}</span>
              {series.map((s) => (
                <span key={s.name} className="flex justify-between gap-4">
                  <span className="flex items-center gap-1.5 text-fg-3">
                    <span className="h-2 w-2 rounded-sm" style={{ background: s.color }} />
                    {s.name}
                  </span>
                  <b className="font-semibold text-fg">{s.values[hover] === null || s.values[hover] === undefined ? "n/a" : formatY(s.values[hover] as number)}</b>
                </span>
              ))}
              {flagged?.has(hover) && <span className="border-t border-[#222E48] pt-1.5 text-warn-fg">{flagLabel}</span>}
            </div>
          </>
        )}
        <div
          role="img"
          aria-label={ariaLabel}
          tabIndex={0}
          onKeyDown={onKey}
          onBlur={() => setHover(null)}
          onMouseLeave={() => setHover(null)}
          onMouseMove={(e) => {
            const r = e.currentTarget.getBoundingClientRect();
            const i = Math.round(((e.clientX - r.left) / r.width) * (n - 1));
            setHover(Math.max(0, Math.min(n - 1, i)));
          }}
          className="absolute inset-0 cursor-crosshair rounded focus:outline-none focus-visible:ring-1 focus-visible:ring-brand/50"
        />
      </div>
      <div className="num relative mt-2.5 h-4 text-[11px] text-mute">
        {xTickIdx.map((i, k) => (
          <span
            key={i}
            className="absolute whitespace-nowrap"
            style={{
              left: `${pct(i)}%`,
              transform: k === 0 ? "none" : k === xTickIdx.length - 1 ? "translateX(-100%)" : "translateX(-50%)",
            }}
          >
            {formatX(x[i] ?? "")}
          </span>
        ))}
      </div>
    </div>
  );
});
