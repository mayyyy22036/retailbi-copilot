"use client";

/** Briques d'interface du design system : panneaux, en-têtes, sélecteurs, états de chargement, d'erreur, vides. */

import type { ReactNode } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";

import { cn } from "@/lib/cn";

export function Panel({ children, className, ...rest }: { children: ReactNode; className?: string } & React.HTMLAttributes<HTMLElement>) {
  return (
    <section className={cn("panel min-w-0 animate-rise", className)} {...rest}>
      {children}
    </section>
  );
}

export function PanelHeader({
  title,
  subtitle,
  icon,
  actions,
  id,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  icon?: ReactNode;
  actions?: ReactNode;
  id?: string;
}) {
  return (
    <div className="panel-head">
      <div className="flex min-w-0 items-start gap-2">
        {icon && <span className="mt-0.5 shrink-0">{icon}</span>}
        <div className="flex min-w-0 flex-col gap-0.5">
          <h2 id={id} className="panel-title">
            {title}
          </h2>
          {subtitle && <p className="text-xs text-mute">{subtitle}</p>}
        </div>
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="flex animate-rise flex-wrap items-end justify-between gap-4">
      <div className="flex flex-col gap-1.5">
        <p className="text-xs font-medium text-mute">{eyebrow}</p>
        <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-fg">{title}</h1>
        {description && <p className="text-sm text-fg-3">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export interface SegmentOption<T extends string> {
  value: T;
  label: string;
}

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
  size = "md",
}: {
  options: readonly SegmentOption<T>[];
  value: T;
  onChange: (value: T) => void;
  label: string;
  size?: "sm" | "md";
}) {
  return (
    <div role="group" aria-label={label} className="flex gap-0.5 rounded-ctl border border-[#1E2A40] bg-sunk p-[3px]">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={o.value === value}
          onClick={() => onChange(o.value)}
          className={cn(
            "rounded-chip px-2.5 font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-brand/60",
            size === "sm" ? "h-6 text-[11.5px]" : "h-[26px] text-xs",
            o.value === value ? "bg-[#1A2540] text-white" : "text-fg-3 hover:text-white",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden className={cn("skeleton", className)} />;
}

export function LoadingBlock({ lines = 3, chart = false }: { lines?: number; chart?: boolean }) {
  return (
    <div role="status" aria-label="Chargement" className="flex flex-col gap-2.5 p-[18px]">
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} className={cn("h-3", i % 3 === 0 ? "w-11/12" : i % 3 === 1 ? "w-3/4" : "w-5/6")} />
      ))}
      {chart && <Skeleton className="mt-2 h-40 w-full rounded-ctl" />}
    </div>
  );
}

export function ErrorState({ message, onRetry, hint }: { message: string; onRetry?: () => void; hint?: string }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-2 p-[18px] text-sm">
      <p className="flex items-center gap-2 text-bad-fg">
        <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden /> {message}
      </p>
      {hint && <p className="text-xs text-mute">{hint}</p>}
      {onRetry && (
        <button type="button" className="btn h-7 text-xs" onClick={onRetry}>
          <RotateCcw className="h-3.5 w-3.5" aria-hidden /> Réessayer
        </button>
      )}
    </div>
  );
}

export function EmptyState({ icon, title, children, action }: { icon: ReactNode; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-3 px-6 py-10 text-center">
      <span className="flex h-11 w-11 items-center justify-center rounded-panel border border-dashed border-line-hover text-mute">{icon}</span>
      <div className="flex flex-col gap-1">
        <p className="text-[14px] font-medium text-fg">{title}</p>
        {children && <div className="max-w-sm text-[12.5px] leading-relaxed text-fg-3">{children}</div>}
      </div>
      {action}
    </div>
  );
}

const TONES = {
  neutral: "bg-[#121A2B] text-fg-3",
  brand: "bg-brand-soft text-[#9EC2FF]",
  ai: "bg-ai-bg text-[#CBBEFF]",
  ok: "bg-ok-bg text-ok-fg",
  warn: "bg-warn-bg text-warn-fg",
  bad: "bg-bad-bg text-bad-fg",
  cyan: "bg-cyan-bg text-cyan-fg",
} as const;

export type Tone = keyof typeof TONES;

export function Chip({ tone = "neutral", children, className, title }: { tone?: Tone; children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={cn("chip", TONES[tone], className)}>
      {children}
    </span>
  );
}

/** Évolution avec flèche ET signe : la couleur n'est jamais seule à porter le sens. */
export function Delta({ value, label }: { value: number | null; label: string }) {
  if (value === null) return <Chip title="Pas de période comparable complète">non définie</Chip>;
  const up = value > 0;
  return (
    <Chip tone={value === 0 ? "neutral" : up ? "ok" : "bad"} className="num font-semibold">
      {value === 0 ? "=" : up ? "▲" : "▼"} {label}
    </Chip>
  );
}

export function Dot({ className }: { className?: string }) {
  return <span aria-hidden className={cn("inline-block h-1.5 w-1.5 shrink-0 rounded-full", className)} />;
}

export function Legend({ items }: { items: { label: string; color: string; dashed?: boolean }[] }) {
  return (
    <ul className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-fg-3" aria-label="Légende">
      {items.map((i) => (
        <li key={i.label} className="flex items-center gap-1.5">
          <span
            aria-hidden
            className="inline-block w-3.5"
            style={i.dashed ? { borderTop: `2px dashed ${i.color}` } : { height: 2, background: i.color, borderRadius: 2 }}
          />
          {i.label}
        </li>
      ))}
    </ul>
  );
}
