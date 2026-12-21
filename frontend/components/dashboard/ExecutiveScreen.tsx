"use client";

/**
 * Vue exécutive : KPI du dernier mois complet (/api/v1/kpi/summary), évolution (/api/v1/kpi), catégories, univers
 * et comportement d'achat (POST /sql en lecture seule), constats automatiques tirés de /trends et /alerts.
 * Aucun chiffre de démonstration : tout vient de l'API, et chaque bloc a ses états chargement / erreur / vide.
 */

import { useMemo, useState } from "react";
import { ArrowDownRight, ArrowUpRight, Info, PackageX, Sparkles } from "lucide-react";

import { BarList, Sparkline } from "@/components/charts/BarList";
import { LineChart } from "@/components/charts/LineChart";
import { Page } from "@/components/ui/Page";
import { Chip, Delta, EmptyState, ErrorState, LoadingBlock, PageHeader, Panel, PanelHeader, Segmented } from "@/components/ui/primitives";
import { useAskCopilot } from "@/hooks/useAskCopilot";
import { useAsync } from "@/hooks/useAsync";
import { fetchAlerts } from "@/lib/analytics";
import { getKpiSeries, getKpiSummary, getTrends, runSql, type Grain, type KpiId, type KpiValue } from "@/lib/api";
import { fmtCompact, fmtDate, fmtGrowth, fmtMonth, fmtShare } from "@/lib/format";

import { AGE_FR, Q, toNum, toStr, UNIVERS_FR, WEEKDAYS } from "./queries";

const CHANNELS = [
  { value: "0", label: "Tous canaux" },
  { value: "1", label: "Canal 1" },
  { value: "2", label: "Canal 2" },
] as const;
type ChannelValue = (typeof CHANNELS)[number]["value"];

const MEASURES = [
  { value: "ca", label: "Chiffre d'affaires" },
  { value: "volume", label: "Volume" },
  { value: "clients_actifs", label: "Clients actifs" },
] as const;
type Measure = (typeof MEASURES)[number]["value"];

const UNIT_SHORT: Partial<Record<KpiId, string>> = {
  ca: "indice",
  volume: "unités",
  prix_moyen: "indice",
  panier_moyen: "indice / panier",
  clients_actifs: "clients",
  rotation_stock: "fois",
};

function KpiTile({ kpi, spark }: { kpi: KpiValue; spark: number[] }) {
  return (
    <div className="panel flex min-w-0 animate-rise flex-col gap-2.5 p-4" title={kpi.formula ?? undefined}>
      <div className="flex items-center justify-between gap-2">
        <p className="truncate text-[12.5px] font-medium text-fg-3">{kpi.label}</p>
        {kpi.synthetic && (
          <Chip tone="warn" title="Calculé sur un stock simulé : le jeu de données ne contient pas de stock réel">
            simulé
          </Chip>
        )}
      </div>
      <div className="flex items-end justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-1">
          <p className="num truncate text-[24px] font-semibold leading-none tracking-[-0.02em] text-fg">{fmtCompact(kpi.value)}</p>
          <p className="truncate text-[11px] text-mute">{UNIT_SHORT[kpi.id] ?? kpi.unit}</p>
        </div>
        <Sparkline values={spark} color={kpi.synthetic ? "#C0841F" : "#4C8DFF"} width={84} height={30} />
      </div>
      <div className="flex items-center gap-2 text-[11.5px] text-mute">
        <Delta value={kpi.growthPct} label={fmtGrowth(kpi.growthPct)} />
        <span>vs mois précédent</span>
      </div>
    </div>
  );
}

interface Insight {
  tone: "up" | "down" | "alert";
  text: string;
  question: string;
}

export function ExecutiveScreen() {
  const [channelValue, setChannelValue] = useState<ChannelValue>("0");
  const [grain, setGrain] = useState<Extract<Grain, "semaine" | "mois">>("mois");
  const [measure, setMeasure] = useState<Measure>("ca");
  const channel = Number(channelValue);
  const ask = useAskCopilot();

  const summary = useAsync((s) => getKpiSummary("mois", channel, s), [channel]);
  const monthly = useAsync((s) => getKpiSeries("mois", channel, s), [channel]);
  const chartSeries = useAsync((s) => getKpiSeries(grain, channel, s), [grain, channel]);
  const categories = useAsync((s) => runSql(Q.categories(channel), s), [channel]);
  const univers = useAsync((s) => runSql(Q.univers(channel), s), [channel]);
  const ages = useAsync((s) => runSql(Q.ages(channel), s), [channel]);
  const weekdays = useAsync((s) => runSql(Q.weekdays(channel), s), [channel]);
  const insights = useAsync(async (s): Promise<Insight[]> => {
    const [up, down, alerts] = await Promise.allSettled([
      getTrends({ axis: "categorie", granularity: "mois", direction: "hausse", topN: 2 }, s),
      getTrends({ axis: "categorie", granularity: "mois", direction: "baisse", topN: 1 }, s),
      fetchAlerts(7, 1, s),
    ]);
    const out: Insight[] = [];
    if (up.status === "fulfilled" && up.value.recent) {
      const period = fmtMonth(up.value.recent.start);
      const market = up.value.marketGrowthPct;
      for (const r of up.value.rows.filter((r) => (r.growthPct ?? 0) > 0)) {
        out.push({
          tone: "up",
          text: `${r.label} progresse de ${fmtGrowth(r.growthPct)} en ${period}${market !== null ? `, quand l'ensemble des ventes fait ${fmtGrowth(market)}` : ""}.`,
          question: `Pourquoi les ventes de ${r.label} augmentent-elles en ${period} ?`,
        });
      }
    }
    if (down.status === "fulfilled" && down.value.recent) {
      const r = down.value.rows.find((x) => (x.growthPct ?? 0) < 0);
      if (r) {
        const period = fmtMonth(down.value.recent.start);
        out.push({ tone: "down", text: `${r.label} recule de ${fmtGrowth(r.growthPct)} en ${period}.`, question: `Quelles catégories baissent le plus en ${period} ?` });
      }
    }
    if (alerts.status === "fulfilled" && alerts.value.alert_count > 0) {
      out.push({
        tone: "alert",
        text: `${alerts.value.alert_count} article(s) suivis risquent une rupture sous 7 jours (stock simulé).`,
        question: "Quels articles risquent une rupture de stock ?",
      });
    }
    if (out.length === 0 && up.status === "rejected") throw up.reason instanceof Error ? up.reason : new Error("Analyses indisponibles");
    return out;
  }, []);

  const sparks = useMemo(() => {
    const pts = (monthly.data?.series ?? []).filter((p) => p.complete).slice(-12);
    return Object.fromEntries(
      (["ca", "volume", "prix_moyen", "panier_moyen", "clients_actifs", "rotation_stock"] as KpiId[]).map((k) => [
        k,
        pts.map((p) => p.values[k]).filter((v): v is number => v !== null),
      ]),
    ) as Record<KpiId, number[]>;
  }, [monthly.data]);

  const chart = useMemo(() => {
    const pts = chartSeries.data?.series ?? [];
    return {
      x: pts.map((p) => p.periodStart),
      values: pts.map((p) => p.values[measure]),
      flagged: new Set(pts.flatMap((p, i) => (p.complete ? [] : [i]))),
    };
  }, [chartSeries.data, measure]);

  const catItems = (categories.data?.rows ?? []).map((r) => ({ label: toStr(r[0]), value: toNum(r[1]) ?? 0, note: `${fmtCompact(toNum(r[2]))} u.` }));
  const univTotal = (univers.data?.rows ?? []).reduce((s, r) => s + (toNum(r[1]) ?? 0), 0) || 1;
  const univItems = (univers.data?.rows ?? []).map((r) => {
    const v = toNum(r[1]) ?? 0;
    return { label: UNIVERS_FR[toStr(r[0])] ?? toStr(r[0]), value: v, display: fmtShare((v / univTotal) * 100) };
  });
  const ageItems = (ages.data?.rows ?? []).map((r) => ({ label: AGE_FR(toStr(r[0])), value: toNum(r[1]) ?? 0, note: `${fmtCompact(toNum(r[2]))} clients` }));
  const dayTotal = (weekdays.data?.rows ?? []).reduce((s, r) => s + (toNum(r[1]) ?? 0), 0) || 1;
  const dayItems = (weekdays.data?.rows ?? []).map((r) => {
    const v = toNum(r[1]) ?? 0;
    const d = toNum(r[0]);
    return { label: d !== null ? (WEEKDAYS[d - 1] ?? String(d)) : "?", value: v, display: fmtShare((v / dayTotal) * 100) };
  });
  const topDay = dayItems.reduce<(typeof dayItems)[number] | null>((a, b) => (!a || b.value > a.value ? b : a), null);

  const period = summary.data?.period;
  const measureLabel = MEASURES.find((m) => m.value === measure)?.label ?? "";

  return (
    <Page>
      <PageHeader
        eyebrow="Pilotage"
        title="Vue exécutive"
        description={
          period
            ? `Dernier mois complet : ${fmtMonth(period.start)}, comparé au mois précédent. Prix exprimés en indice, pas en euros.`
            : "Indicateurs clés des ventes, calculés sur la vue matérialisée des KPI."
        }
        actions={<Segmented label="Canal de vente" options={CHANNELS} value={channelValue} onChange={setChannelValue} />}
      />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 2xl:grid-cols-6">
        {summary.loading && !summary.data && Array.from({ length: 6 }, (_, i) => <div key={i} className="panel h-[132px] skeleton" />)}
        {summary.error && (
          <Panel className="col-span-full">
            <ErrorState message={`Indicateurs indisponibles (${summary.error}).`} hint="La vue des KPI existe-t-elle ? (python scripts/kpi_views.py --create)" onRetry={summary.reload} />
          </Panel>
        )}
        {summary.data?.kpis.map((k) => <KpiTile key={k.id} kpi={k} spark={sparks[k.id] ?? []} />)}
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(320px,1fr)]">
        <Panel>
          <PanelHeader
            title="Évolution des ventes"
            subtitle={`${measureLabel} par ${grain === "mois" ? "mois" : "semaine"}${chartSeries.data?.firstDay ? `, du ${fmtDate(chartSeries.data.firstDay)} au ${fmtDate(chartSeries.data.lastDay)}` : ""}`}
            actions={
              <>
                <Segmented size="sm" label="Mesure" options={MEASURES} value={measure} onChange={setMeasure} />
                <Segmented
                  size="sm"
                  label="Granularité"
                  options={[
                    { value: "semaine", label: "Semaine" },
                    { value: "mois", label: "Mois" },
                  ]}
                  value={grain}
                  onChange={setGrain}
                />
              </>
            }
          />
          <div className="p-[18px]">
            {chartSeries.loading && !chartSeries.data && <LoadingBlock lines={0} chart />}
            {chartSeries.error && <ErrorState message={`Série indisponible (${chartSeries.error}).`} onRetry={chartSeries.reload} />}
            {chartSeries.data && chart.x.length > 0 && (
              <>
                <LineChart
                  x={chart.x}
                  series={[{ name: measureLabel, color: "#4C8DFF", values: chart.values, area: true }]}
                  formatX={(v) => (grain === "mois" ? fmtMonth(v) : fmtDate(v))}
                  formatY={(v) => fmtCompact(v)}
                  flagged={chart.flagged}
                  flagLabel="période incomplète"
                  ariaLabel={`${measureLabel} par ${grain}`}
                  height={250}
                />
                {chart.flagged.size > 0 && (
                  <p className="mt-3 flex items-center gap-1.5 text-[11.5px] text-mute">
                    <span className="inline-block h-2.5 w-2.5 rounded-full border-2 border-warn" aria-hidden />
                    Point cerclé : période incomplète (début ou fin de l&apos;historique), à ne pas comparer telle quelle.
                  </p>
                )}
              </>
            )}
            {chartSeries.data && chart.x.length === 0 && <EmptyState icon={<Info className="h-5 w-5" />} title="Aucune période dans la vue des KPI" />}
          </div>
        </Panel>

        <Panel className="border-ai-line/60">
          <PanelHeader
            title={<span className="text-ai-fg">Constats automatiques</span>}
            subtitle="Calculés sur les chiffres, sans modèle de langage"
            icon={<Sparkles className="h-4 w-4 text-ai" aria-hidden />}
          />
          {insights.loading && !insights.data && <LoadingBlock lines={5} />}
          {insights.error && <ErrorState message={`Analyses indisponibles (${insights.error}).`} onRetry={insights.reload} />}
          {insights.data && insights.data.length === 0 && (
            <EmptyState icon={<Sparkles className="h-5 w-5" />} title="Rien de notable ce mois-ci">
              Aucune hausse, baisse ou alerte ne dépasse les seuils.
            </EmptyState>
          )}
          {insights.data && insights.data.length > 0 && (
            <ul className="flex flex-col">
              {insights.data.map((ins) => (
                <li key={ins.text} className="flex gap-3 border-b border-line-soft px-[18px] py-3.5 last:border-b-0">
                  <span className="mt-0.5 shrink-0">
                    {ins.tone === "up" ? (
                      <ArrowUpRight className="h-4 w-4 text-ok-fg" aria-label="hausse" />
                    ) : ins.tone === "down" ? (
                      <ArrowDownRight className="h-4 w-4 text-bad-fg" aria-label="baisse" />
                    ) : (
                      <PackageX className="h-4 w-4 text-warn-fg" aria-label="alerte" />
                    )}
                  </span>
                  <div className="flex min-w-0 flex-col gap-1.5">
                    <p className="text-[13px] leading-snug text-fg-2">{ins.text}</p>
                    <button type="button" onClick={() => ask(ins.question)} className="w-fit text-xs font-medium text-ai-fg hover:underline">
                      Approfondir avec le Copilote →
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>

      <div className="grid gap-4 lg:grid-cols-2 2xl:grid-cols-3">
        <Panel>
          <PanelHeader title="Catégories les plus vendues" subtitle="Chiffre d'affaires (indice) sur toute la période, unités en gris" />
          <div className="p-[18px]">
            {categories.loading && !categories.data && <LoadingBlock lines={6} />}
            {categories.error && <ErrorState message={categories.error} onRetry={categories.reload} />}
            {categories.data && <BarList items={catItems} format={fmtCompact} labelWidth={130} ariaLabel="Chiffre d'affaires par catégorie" />}
          </div>
        </Panel>

        <Panel>
          <PanelHeader title="Répartition par univers" subtitle="Part du chiffre d'affaires" />
          <div className="p-[18px]">
            {univers.loading && !univers.data && <LoadingBlock lines={5} />}
            {univers.error && <ErrorState message={univers.error} onRetry={univers.reload} />}
            {univers.data && <BarList items={univItems} color="#139FB1" labelWidth={120} ariaLabel="Part du chiffre d'affaires par univers" />}
          </div>
        </Panel>

        <Panel className="lg:col-span-2 2xl:col-span-1">
          <PanelHeader title="Comportement d'achat" subtitle="Chiffre d'affaires par âge, ventes par jour de semaine" />
          <div className="grid gap-5 p-[18px] md:grid-cols-2 2xl:grid-cols-1">
            <div className="flex flex-col gap-2">
              <p className="eyebrow">Par tranche d&apos;âge</p>
              {ages.loading && !ages.data && <LoadingBlock lines={4} />}
              {ages.error && <ErrorState message={ages.error} onRetry={ages.reload} />}
              {ages.data && <BarList items={ageItems} color="#8B74F0" format={fmtCompact} labelWidth={110} ariaLabel="Chiffre d'affaires par tranche d'âge" />}
            </div>
            <div className="flex flex-col gap-2">
              <p className="eyebrow">Par jour de la semaine</p>
              {weekdays.loading && !weekdays.data && <LoadingBlock lines={4} />}
              {weekdays.error && <ErrorState message={weekdays.error} onRetry={weekdays.reload} />}
              {weekdays.data && (
                <>
                  <BarList
                    items={dayItems.map((d) => ({ ...d, highlight: d === topDay }))}
                    color="#C0841F"
                    labelWidth={80}
                    ariaLabel="Part des ventes par jour de semaine"
                  />
                  {topDay && <p className="text-xs text-mute">Jour le plus fort : {topDay.label} ({topDay.display} des articles vendus).</p>}
                </>
              )}
            </div>
          </div>
        </Panel>
      </div>

      <p className="text-[11.5px] text-mute">
        Jeu de données H&amp;M (Kaggle) : échantillon de 5 % des clients, du 20 sept. 2018 au 22 sept. 2020. Les canaux 1 et 2 ne sont pas
        documentés par la source.
      </p>
    </Page>
  );
}
