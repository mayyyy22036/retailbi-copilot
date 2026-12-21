import { Activity, Database, FlaskConical, GitBranch, LayoutDashboard, SlidersHorizontal, Sparkles, type LucideIcon } from "lucide-react";

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  badge?: string;
}

export const NAV_MAIN: NavItem[] = [
  { href: "/", label: "Vue exécutive", icon: LayoutDashboard },
  { href: "/copilote", label: "Copilote IA", icon: Sparkles, badge: "IA" },
  { href: "/donnees", label: "Data Explorer", icon: Database },
  { href: "/rag-studio", label: "RAG Studio", icon: GitBranch },
  { href: "/analytics", label: "Analytics Lab", icon: FlaskConical },
];

export const NAV_SYSTEM: NavItem[] = [
  { href: "/monitoring", label: "Monitoring", icon: Activity },
  { href: "/reglages", label: "Réglages", icon: SlidersHorizontal },
];

export const ALL_NAV = [...NAV_MAIN, ...NAV_SYSTEM];

export function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}
