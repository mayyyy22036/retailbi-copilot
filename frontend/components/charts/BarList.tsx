"use client";

/** Barres horizontales triées : comparer des catégories. Valeur exacte au bout de chaque barre (pas de légende). */

import { memo, useState } from "react";

import { cn } from "@/lib/cn";

export interface BarItem {
  label: string;
  value: number;
  /** Texte affiché à droite (sinon la valeur formatée). */
  display?: string;
  /** Petit texte secondaire (évolution...). */
  note?: string;
  noteTone?: "up" | "down" | "neutral";
  highlight?: boolean;
}

export const BarList = memo(function BarList({
  items,
  color = "#4C8DFF",
  dimColor = "#2B4A85",
  labelWidth = 150,
  format = (v: number) => v.toLocaleString("fr-FR"),
  ariaLabel,
}: {
  items: BarItem[];
  color?: string;
  dimColor?: string;
  labelWidth?: number;
  format?: (v: number) => string;
  ariaLabel: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(...items.map((i) => i.value), 0) || 1;
  const anyHighlight = items.some((i) => i.highlight);
  return (
    <ul aria-label={ariaLabel} className="flex flex-col gap-1.5">
      {items.map((item, idx) => (
        <li
          key={item.label}
          onMouseEnter={() => setHover(idx)}
          onMouseLeave={() => setHover(null)}
          className={cn("num grid items-center gap-3 rounded-chip py-[3px] text-[12.5px] transition-colors", hover === idx && "bg-hover")}
          style={{ gridTemplateColumns: `${labelWidth}px minmax(0,1fr) auto` }}
        >
          <span className="truncate pl-1.5 text-fg-2" title={item.label}>
            {item.label}
          </span>
          <span className="relative h-3.5">
            <span
              className="absolute inset-y-0 left-0 rounded-r transition-[width] duration-500"
              style={{
                width: `${Math.max(1, (item.value / max) * 100)}%`,
                background: anyHighlight && !item.highlight ? dimColor : color,
              }}
            />
          </span>
          <span className="flex items-baseline justify-end gap-2 pr-1.5 text-right">
            <span className="text-fg">{item.display ?? format(item.value)}</span>
            {item.note && (
              <span
                className={cn(
                  "text-[11px]",
                  item.noteTone === "up" ? "text-ok-fg" : item.noteTone === "down" ? "text-bad-fg" : "text-mute",
                )}
              >
                {item.note}
              </span>
            )}
          </span>
        </li>
      ))}
    </ul>
  );
});

export function Sparkline({ values, color = "#4C8DFF", width = 96, height = 30 }: { values: number[]; color?: string; width?: number; height?: number }) {
  if (values.length < 2) return null;
  const max = Math.max(...values);
  const min = Math.min(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => [(i / (values.length - 1)) * width, height - 2 - ((v - min) / span) * (height - 4)] as const);
  const d = pts.map(([px, py], i) => `${i ? "L" : "M"}${px.toFixed(1)} ${py.toFixed(1)}`).join(" ");
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden className="shrink-0">
      <path d={`${d} L${width} ${height} L0 ${height} Z`} fill={color} fillOpacity=".12" />
      <path d={d} fill="none" stroke={color} strokeWidth={1.6} strokeLinejoin="round" />
    </svg>
  );
}
