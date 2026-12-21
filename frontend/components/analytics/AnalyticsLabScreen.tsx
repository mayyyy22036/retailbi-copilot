"use client";

/**
 * Analytics Lab : hausses et baisses (/api/v1/trends, US-17), prévision des ventes (/api/v1/forecast, US-21),
 * comparaison des canaux (/api/v1/kpi), fidélité des clients (POST /sql) et alertes de rupture (US-16).
 */

import { useMemo, useState } from "react";
import { Sparkles } from "lucide-react";

import { AlertsPanel } from "@/components/AlertsPanel";
import { BarList } from "@/components/charts/BarList";
import { LineChart } from "@/components/charts/LineChart";
import { Page } from "@/components/ui/Page";
import { Chip, ErrorState, Legend, LoadingBlock, PageHeader, Panel, PanelHeader, Segmented } from "@/components/ui/primitives";
import { useApp } from "@/context/AppContext";
import { useAskCopilot } from "@/hooks/useAskCopilot";
import { useAsync } from "@/hooks/useAsync";
import { getForecast, getKpiSeries, getTrends, runSql, type TrendAxis, type TrendGranularity } from "@/lib/api";
import { fmtCompact, fmtDate, fmtGrowth, fmtInt, fmtMonth, fmtShare } from "@/lib/format";

import { toNum, toStr } from "../dashboard/queries";

const AXES = [
  { value: "categorie", label: "Catégorie" },
  { value: "couleur", label: "Couleur" },
  { value: "famille", label: "Famille" },
  { value: "univers", label: "Univers" },
  { value: "motif", label: "Motif" },
] as const satisfies readonly { value: TrendAxis; label: string }[];

const GRANULARITIES = [
  { value: "semaine", label: "Semaine" },
  { value: "mois", label: "Mois" },
  { value: "trimestre", label: "Trimestre" },
] as const satisfies readonly { value: TrendGranularity; label: string }[];

const MAE_LABELS: Record<string, string> = { modele: "modèle", naive_semaine_precedente: "semaine précédente répétée" };

const LOYALTY_SQL = `WITH c AS (
  SELECT customer_key, count(DISTINCT date_key) AS visites, sum(price) AS ca
  FROM fact_sales GROUP BY customer_key
)
SELECT CASE WHEN visites = 1 THEN '1 jour d''achat' WHEN visites <= 3 THEN '2 à 3 jours'
            WHEN visites <= 9 THEN '4 à 9 jours' ELSE '10 jours et plus' END AS segment,
       count(*) AS clients, sum(ca) AS ca, min(visites) AS ordre
FROM c GROUP BY 1 ORDER BY ordre LIMIT 10`;

export function AnalyticsLabScreen() {
  const ask = useAskCopilot();
  const { chat } = useApp();
  const [axis, setAxis] = useState<(typeof AXES)[number]["value"]>("categorie");
  const [granularity, setGranularity] = useState<(typeof GRANULARITIES)[number]["value"]>("mois");
  const [direction, setDirection] = useState<"hausse" | "baisse">("hausse");
  const [horizon, setHorizon] = useState<"7" | "14" | "28">("14");

  const trends = useAsync((s) => getTrends({ axis, granularity, direction, topN: 8 }, s), [axis, granularity, direction]);
  const forecast = useAsync((s) => getForecast({ horizon: Number(horizon) }, s), [horizon]);
  const channels = useAsync(async (s) => Promise.all([getKpiSeries("mois", 1, s), getKpiSeries("mois", 2, s)]), []);
  const loyalty = useAsync((s) => runSql(LOYALTY_SQL, s), []);

  const fc = useMemo(() => {
    const f = forecast.data;
    if (!f) return null;
    const x = [...f.history.map((p) => p.date), ...f.forecast.map((p) => p.date)];
    const h = f.history.length;
    return {
      x,
      shadeFrom: h,
      series: [
        { name: "Ventes observées", color: "#4C8DFF", values: [...f.history.map((p) => p.units), ...f.forecast.map(() => null)] },
        {
          name: "Prévision",
          color: "#8B74F0",
          dashed: true,
          values: [...f.history.map((p, i) => (i === h - 1 ? p.units : null)), ...f.forecast.map((p) => p.units)],
        },
      ],
    };
  }, [forecast.data]);

  const ch = useMemo(() => {
    if (!channels.data) return null;
    const [c1, c2] = channels.data;
    const x = c1.series.map((p) => p.periodStart);
    const byStart = new Map(c2.series.map((p) => [p.periodStart, p]));
    return {
      x,
      flagged: new Set(c1.series.flatMap((p, i) => (p.complete ? [] : [i]))),
      series: [
        { name: "Canal 1", color: "#4C8DFF", values: c1.series.map((p) => p.values.volume) },
        { name: "Canal 2", color: "#C0841F", values: x.map((d) => byStart.get(d)?.values.volume ?? null) },
      ],
    };
  }, [channels.data]);

  const loyaltyTotal = (loyalty.data?.rows ?? []).reduce((s, r) => s + (toNum(r[2]) ?? 0), 0) || 1;
  const axisLabel = AXES.find((a) => a.value === axis)?.label.toLowerCase() ?? "";
  const mae = forecast.data?.backtestMae;

  return (
    <Page>
      <PageHeader
        eyebrow="Analyses"
        title="Analytics Lab"
        description="Hausses et baisses, prévision, canaux, fidélité et alertes. Chaque bloc peut être approfondi par le Copilote."
      />

      <Panel>
        <PanelHeader
          title={direction === "hausse" ? "Plus fortes hausses" : "Plus fortes baisses"}
          subtitle={
            trends.data?.recent && trends.data.previous
              ? `${fmtDate(trends.data.recent.start)} – ${fmtDate(trends.data.recent.end)} comparé à ${fmtDate(trends.data.previous.start)} – ${fmtDate(trends.data.previous.end)}, en articles vendus`
              : "Évolution des articles vendus entre deux périodes consécutives"
          }
          actions={
            <>
              <Segmented size="sm" label="Axe" options={AXES} value={axis} onChange={setAxis} />
              <Segmented size="sm" label="Période" options={GRANULARITIES} value={granularity} onChange={setGranularity} />
              <Segmented
                size="sm"
                label="Sens"
                options={[
                  { value: "hausse", label: "Hausses" },
                  { value: "baisse", label: "Baisses" },
                ]}
                value={direction}
                onChange={setDirection}
              />
            </>
          }
        />
        <div className="flex flex-col gap-3 p-[18px]">
          {trends.loading && !trends.data && <LoadingBlock lines={6} />}
          {trends.error && <ErrorState message={`Tendances indisponibles (${trends.error}).`} onRetry={trends.reload} />}
          {trends.data && (
            <>
              <BarList
                items={trends.data.rows.map((r) => ({
                  label: r.label,
                  value: Math.abs(r.growthPct ?? 0),
                  display: fmtGrowth(r.growthPct),
                  note: `${fmtInt(r.unitsBefore)} → ${fmtInt(r.unitsAfter)} u.`,
                }))}
                color={direction === "hausse" ? "#139FB1" : "#C0841F"}
                labelWidth={160}
                ariaLabel={`Évolution par ${axisLabel}`}
              />
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-mute">
                <span>
                  Ensemble des ventes sur la même période : <b className="num font-medium text-fg-2">{fmtGrowth(trends.data.marketGrowthPct)}</b>. Seuls les
                  éléments avec assez de ventes sont classés.
                </span>
                <button
                  type="button"
                  className="btn btn-ai h-7 text-xs"
                  disabled={chat.isBusy}
                  onClick={() => ask(`Quelles ${axisLabel}s sont en ${direction} ce ${granularity === "semaine" ? "dernière semaine" : `dernier ${granularity}`} et pourquoi ?`)}
                >
                  <Sparkles className="h-3.5 w-3.5" aria-hidden /> Expliquer avec le Copilote
                </button>
              </div>
            </>
          )}
        </div>
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel>
          <PanelHeader
            title="Prévision des ventes"
            subtitle="Articles vendus par jour, 8 dernières semaines et prévision (Holt-Winters)"
            actions={
              <Segmented
                size="sm"
                label="Horizon"
                options={[
                  { value: "7", label: "7 j" },
                  { value: "14", label: "14 j" },
                  { value: "28", label: "28 j" },
                ]}
                value={horizon}
                onChange={setHorizon}
              />
            }
          />
          <div className="flex flex-col gap-3 p-[18px]">
            {forecast.loading && !forecast.data && <LoadingBlock lines={0} chart />}
            {forecast.error && <ErrorState message={`Prévision indisponible (${forecast.error}).`} onRetry={forecast.reload} />}
            {fc && forecast.data && (
              <>
                <Legend
                  items={[
                    { label: "Ventes observées", color: "#4C8DFF" },
                    { label: "Prévision", color: "#8B74F0", dashed: true },
                  ]}
                />
                <LineChart x={fc.x} series={fc.series} shadeFrom={fc.shadeFrom} shadeLabel="prévision" formatX={(d) => fmtDate(d, false)} formatY={fmtCompact} ariaLabel="Ventes observées et prévues" height={220} />
                <p className="text-xs leading-relaxed text-mute">
                  Total prévu sur {forecast.data.horizonDays} jours : <b className="num font-medium text-fg-2">{fmtInt(forecast.data.forecastTotal)}</b> articles (7 derniers
                  jours : {fmtInt(forecast.data.last7dUnits)}).
                  {mae && Object.keys(mae).length > 0 && (
                    <>
                      {" "}
                      Erreur moyenne au backtest :{" "}
                      {Object.entries(mae)
                        .map(([k, v]) => `${MAE_LABELS[k] ?? k} ${fmtCompact(v)}`)
                        .join(", ")}
                      .
                    </>
                  )}
                </p>
              </>
            )}
          </div>
        </Panel>

        <Panel>
          <PanelHeader title="Canal 1 et canal 2" subtitle="Articles vendus par mois (la source ne dit pas ce que recouvre chaque canal)" />
          <div className="flex flex-col gap-3 p-[18px]">
            {channels.loading && !channels.data && <LoadingBlock lines={0} chart />}
            {channels.error && <ErrorState message={`Séries indisponibles (${channels.error}).`} onRetry={channels.reload} />}
            {ch && (
              <>
                <Legend items={ch.series.map((s) => ({ label: s.name, color: s.color }))} />
                <LineChart x={ch.x} series={ch.series} flagged={ch.flagged} formatX={fmtMonth} formatY={fmtCompact} ariaLabel="Articles vendus par mois et par canal" height={220} />
              </>
            )}
          </div>
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
        <Panel>
          <PanelHeader title="Fidélité des clients" subtitle="Clients par nombre de jours d'achat sur deux ans, et leur part du chiffre d'affaires" />
          <div className="flex flex-col gap-3 p-[18px]">
            {loyalty.loading && !loyalty.data && <LoadingBlock lines={4} />}
            {loyalty.error && <ErrorState message={loyalty.error} onRetry={loyalty.reload} />}
            {loyalty.data && (
              <ul className="flex flex-col">
                {loyalty.data.rows.map((r) => {
                  const ca = toNum(r[2]) ?? 0;
                  return (
                    <li key={toStr(r[0])} className="grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-4 border-b border-line-soft py-2.5 text-[13px] last:border-b-0">
                      <span className="text-fg">{toStr(r[0])}</span>
                      <span className="num text-right text-fg-2">{fmtInt(toNum(r[1]))} clients</span>
                      <Chip tone="brand" className="num w-[92px] justify-end">
                        {fmtShare((ca / loyaltyTotal) * 100)} du CA
                      </Chip>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </Panel>

        <AlertsPanel onExplain={ask} disabled={chat.isBusy} />
      </div>
    </Page>
  );
}
