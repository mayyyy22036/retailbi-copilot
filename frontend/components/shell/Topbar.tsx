"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { Bell, Search } from "lucide-react";

import { useApp } from "@/context/AppContext";
import { useApiHealth } from "@/hooks/useApiHealth";
import { useAsync } from "@/hooks/useAsync";
import { API_V1 } from "@/lib/config";
import { cn } from "@/lib/cn";

import { ALL_NAV, isActive } from "./nav";

const HEALTH = {
  checking: { label: "Vérification…", dot: "bg-mute", box: "border-line-strong bg-sunk text-fg-3" },
  ok: { label: "Systèmes opérationnels", dot: "bg-ok animate-pulse", box: "border-ok-line bg-[#0A1918] text-[#7EE2B8]" },
  degraded: { label: "Service dégradé", dot: "bg-warn", box: "border-warn-line bg-warn-bg text-warn-fg" },
  down: { label: "API injoignable", dot: "bg-bad", box: "border-bad-line bg-bad-bg text-bad-fg" },
} as const;

async function alertCount(signal: AbortSignal): Promise<number> {
  const res = await fetch(`${API_V1}/alerts?limit=1`, { signal, cache: "no-store" });
  if (!res.ok) throw new Error(String(res.status));
  const body: unknown = await res.json();
  return typeof body === "object" && body !== null && typeof (body as { alert_count?: unknown }).alert_count === "number"
    ? (body as { alert_count: number }).alert_count
    : 0;
}

export function Topbar() {
  const pathname = usePathname() ?? "/";
  const router = useRouter();
  const { setPendingPrompt } = useApp();
  const health = useApiHealth();
  const alerts = useAsync(alertCount, [], 300_000);
  const [query, setQuery] = useState("");
  const page = ALL_NAV.find((n) => isActive(pathname, n.href))?.label ?? "";
  const h = HEALTH[health.state];

  const ask = (e: FormEvent) => {
    e.preventDefault();
    const q = query.trim();
    if (q.length < 3) return;
    setPendingPrompt(q);
    setQuery("");
    router.push("/copilote");
  };

  return (
    <header className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2.5 border-b border-line bg-[#080D17] px-7 py-2.5">
      <div className="flex min-w-0 items-center gap-1.5 text-[13px] text-mute">
        <span>Retail Intelligence</span>
        <span aria-hidden>/</span>
        <span className="font-medium text-fg">{page}</span>
      </div>
      <div className="flex-1" />
      <form onSubmit={ask} role="search" className="flex h-8 min-w-[220px] flex-[0_1_360px] items-center gap-2 rounded-ctl border border-[#1E2A40] bg-panel pl-2.5 pr-2 text-mute focus-within:border-brand-ring">
        <Search className="h-[15px] w-[15px] shrink-0" aria-hidden />
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="Poser une question au Copilote"
          placeholder="Poser une question sur les ventes…"
          className="min-w-0 flex-1 bg-transparent text-[13px] text-fg outline-none"
        />
        <kbd className="rounded-chip border border-line-strong px-1.5 font-mono text-[10.5px] text-fg-3">Entrée</kbd>
      </form>
      <Link href="/monitoring" title={health.detail} className={cn("inline-flex h-7 items-center gap-[7px] rounded-full border px-2.5 text-xs font-medium", h.box)}>
        <span aria-hidden className={cn("h-1.5 w-1.5 rounded-full", h.dot)} />
        {h.label}
      </Link>
      <Link
        href="/analytics#alertes"
        className="icon-btn relative"
        aria-label={alerts.data ? `Alertes de rupture : ${alerts.data}` : "Alertes de rupture"}
        title="Alertes de rupture (stock synthétique)"
      >
        <Bell className="h-[17px] w-[17px]" strokeWidth={1.7} aria-hidden />
        {alerts.data ? (
          <span className="num absolute -right-0.5 -top-0.5 min-w-[16px] rounded-full border-2 border-[#080D17] bg-s1 px-1 text-center text-[9.5px] font-bold leading-[12px] text-white">
            {alerts.data > 99 ? "99+" : alerts.data}
          </span>
        ) : null}
      </Link>
    </header>
  );
}
