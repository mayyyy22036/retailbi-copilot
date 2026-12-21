"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { cn } from "@/lib/cn";

import { LogoMark } from "./Logo";
import { NAV_MAIN, NAV_SYSTEM, isActive, type NavItem } from "./nav";

function NavLink({ item, active }: { item: NavItem; active: boolean }) {
  const Icon = item.icon;
  return (
    <Link
      href={item.href}
      aria-current={active ? "page" : undefined}
      className={cn(
        "relative flex h-[34px] items-center gap-2.5 rounded-ctl px-2.5 text-[13px] font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-brand/60",
        active ? "bg-active text-white" : "text-fg-3 hover:bg-hover hover:text-fg",
      )}
    >
      {active && <span aria-hidden className="absolute -left-3 top-[9px] h-4 w-0.5 rounded bg-s1" />}
      <Icon className="h-4 w-4" strokeWidth={1.7} aria-hidden />
      <span className="flex-1">{item.label}</span>
      {item.badge && (
        <span className="rounded-chip border border-ai-line bg-ai-hover px-[5px] py-px text-[10px] font-semibold text-ai-fg">{item.badge}</span>
      )}
    </Link>
  );
}

export function Sidebar() {
  const pathname = usePathname() ?? "/";
  return (
    <aside className="flex w-full shrink-0 flex-col gap-[22px] border-b border-line bg-side px-3 pb-3.5 pt-4 md:sticky md:top-0 md:h-screen md:w-[236px] md:border-b-0 md:border-r">
      <Link href="/" className="flex items-center gap-2.5 px-1 py-0.5 text-fg hover:text-fg">
        <LogoMark />
        <span className="flex flex-col leading-tight">
          <span className="text-[13.5px] font-semibold tracking-[-0.01em]">Retail Intelligence</span>
          <span className="text-[11px] text-mute">Copilote BI</span>
        </span>
      </Link>
      <nav aria-label="Navigation principale" className="flex flex-col gap-0.5">
        <p className="eyebrow px-2.5 pb-1.5">Espace de travail</p>
        {NAV_MAIN.map((item) => (
          <NavLink key={item.href} item={item} active={isActive(pathname, item.href)} />
        ))}
        <p className="eyebrow px-2.5 pb-1.5 pt-4">Système</p>
        {NAV_SYSTEM.map((item) => (
          <NavLink key={item.href} item={item} active={isActive(pathname, item.href)} />
        ))}
      </nav>
      <div className="hidden flex-1 md:block" />
      <div className="hidden flex-col gap-1.5 rounded-lg border border-line bg-[#0B111E] px-3 py-[11px] md:flex">
        <p className="eyebrow">Source</p>
        <p className="text-[12.5px] font-medium">Jeu de données H&amp;M (Kaggle)</p>
        <p className="text-[11.5px] leading-normal text-fg-3">Ventes 20/09/2018 → 22/09/2020, échantillon de 5 % des clients. Prix en indice, pas en euros.</p>
      </div>
    </aside>
  );
}
