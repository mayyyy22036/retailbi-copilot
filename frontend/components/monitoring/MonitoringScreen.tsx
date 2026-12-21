"use client";

/**
 * Monitoring : santé des services (/health), latences p50/p95 et objectifs, cache, jetons (/api/v1/metrics),
 * dernières questions tracées (/api/v1/metrics/traces). Rafraîchi toutes les 15 secondes.
 */

import Link from "next/link";
import { Activity, CheckCircle2, CircleSlash, RefreshCw, XCircle } from "lucide-react";

import { Page } from "@/components/ui/Page";
import { Chip, EmptyState, ErrorState, LoadingBlock, PageHeader, Panel, PanelHeader } from "@/components/ui/primitives";
import { useAsync } from "@/hooks/useAsync";
import { getHealth, getMetrics, getTraces, type Pcts } from "@/lib/api";
import { cn } from "@/lib/cn";
import { TRACE_STEPS, fmtClock, fmtInt, fmtMs, fmtPercent } from "@/lib/format";

const REFRESH_MS = 15_000;

function ServiceRow({ name, value, ok, detail }: { name: string; value: string; ok: boolean | null; detail?: string }) {
  return (
    <li className="flex items-center gap-3 border-b border-line-soft px-[18px] py-2.5 last:border-b-0">
      {ok === null ? (
        <CircleSlash className="h-4 w-4 text-mute" aria-label="non configuré" />
      ) : ok ? (
        <CheckCircle2 className="h-4 w-4 text-ok-fg" aria-label="opérationnel" />
      ) : (
        <XCircle className="h-4 w-4 text-bad-fg" aria-label="en échec" />
      )}
      <span className="flex-1 text-[13px] text-fg">{name}</span>
      <span className="max-w-[55%] truncate text-right text-xs text-fg-3" title={detail ?? value}>
        {value}
      </span>
    </li>
  );
}

function Stat({ label, value, sub, tone }: { label: string; value: string; sub?: React.ReactNode; tone?: "ok" | "bad" | null }) {
  return (
    <div className="panel flex min-w-0 flex-col gap-1.5 p-4">
      <p className="text-[12.5px] font-medium text-fg-3">{label}</p>
      <p className={cn("num text-[24px] font-semibold leading-none tracking-[-0.02em]", tone === "bad" ? "text-bad-fg" : "text-fg")}>{value}</p>
      {sub && <div className="text-[11.5px] text-mute">{sub}</div>}
    </div>
  );
}

function Target({ meets, target }: { meets: boolean | null; target: string }) {
  if (meets === null) return <span>objectif {target} · pas encore de mesure</span>;
  return (
    <span className="flex items-center gap-1.5">
      <Chip tone={meets ? "ok" : "bad"}>{meets ? "✓ atteint" : "✗ dépassé"}</Chip> objectif {target}
    </span>
  );
}

function PctRow({ label, p, max }: { label: string; p: Pcts; max: number }) {
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_minmax(80px,1.2fr)_70px_70px] items-center gap-3 text-xs">
      <span className="truncate text-fg-2">{label}</span>
      <span className="relative h-2 rounded-full bg-[#141D30]" aria-hidden>
        {p.p95 !== null && <span className="absolute inset-y-0 left-0 rounded-full bg-[#1E3A73]" style={{ width: `${Math.max(2, (p.p95 / max) * 100)}%` }} />}
        {p.p50 !== null && <span className="absolute inset-y-0 left-0 rounded-full bg-s1" style={{ width: `${Math.max(2, (p.p50 / max) * 100)}%` }} />}
      </span>
      <span className="num text-right text-fg">{fmtMs(p.p50)}</span>
      <span className="num text-right text-fg-3">{fmtMs(p.p95)}</span>
    </li>
  );
}

export function MonitoringScreen() {
  const health = useAsync((s) => getHealth(s), [], REFRESH_MS);
  const metrics = useAsync((s) => getMetrics(200, s), [], REFRESH_MS);
  const traces = useAsync((s) => getTraces(25, s), [], REFRESH_MS);
  const m = metrics.data;
  const h = health.data;
  const stepMax = m ? Math.max(1, ...TRACE_STEPS.map((s) => m.steps[s.key]?.p95 ?? 0)) : 1;
  const reloadAll = () => {
    health.reload();
    metrics.reload();
    traces.reload();
  };

  return (
    <Page>
      <PageHeader
        eyebrow="Système"
        title="Monitoring"
        description="Santé des services, latences mesurées sur les 200 dernières questions et traces détaillées. Actualisé toutes les 15 s."
        actions={
          <button type="button" className="btn" onClick={reloadAll}>
            <RefreshCw className={cn("h-3.5 w-3.5", (metrics.loading || health.loading) && "animate-spin")} aria-hidden /> Actualiser
          </button>
        }
      />

      {metrics.error && (
        <Panel>
          <ErrorState message={`Métriques indisponibles (${metrics.error}).`} hint="L'API est-elle lancée avec la route /api/v1/metrics ?" onRetry={metrics.reload} />
        </Panel>
      )}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-3 2xl:grid-cols-6">
        {!m && metrics.loading && Array.from({ length: 6 }, (_, i) => <div key={i} className="panel skeleton h-[108px]" />)}
        {m && (
          <>
            <Stat
              label="Questions tracées"
              value={fmtInt(m.requests)}
              sub={`${fmtInt(m.ok)} réussies · ${fmtInt(m.errors)} erreurs · ${fmtInt(m.cancelled)} arrêtées`}
              tone={m.errors > 0 && m.errors / Math.max(1, m.requests) > 0.1 ? "bad" : null}
            />
            <Stat label="Premier mot (médiane)" value={fmtMs(m.ttft.p50)} sub={<Target meets={m.meets.ttftP50} target={`< ${fmtMs(m.targets.ttftMs)}`} />} />
            <Stat label="Réponse complète (p95)" value={fmtMs(m.total.p95)} sub={<Target meets={m.meets.totalP95} target={`< ${fmtMs(m.targets.totalP95Ms)}`} />} />
            <Stat
              label="Réponses servies par le cache"
              value={m.cacheHitRate === null ? "n/a" : fmtPercent(m.cacheHitRate)}
              sub={m.cache.enabled ? `seuil de similarité ${m.cache.threshold ?? "?"}` : "cache désactivé"}
            />
            <Stat label="Jetons (estimés)" value={fmtInt(m.tokens.input + m.tokens.output)} sub={`${fmtInt(m.tokens.input)} en entrée · ${fmtInt(m.tokens.output)} en sortie`} />
            <Stat label="Coût estimé" value={`${m.costUsd.toLocaleString("fr-FR", { maximumFractionDigits: 4 })} $`} sub="prix par million de jetons réglés dans .env" />
          </>
        )}
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.4fr)_minmax(300px,1fr)]">
        <Panel>
          <PanelHeader title="Latence par étape" subtitle="Questions calculées (hors cache) : médiane en bleu vif, p95 en bleu sombre" />
          <div className="p-[18px]">
            {!m && metrics.loading && <LoadingBlock lines={6} />}
            {m && (
              <>
                <div className="mb-2 grid grid-cols-[minmax(0,1fr)_minmax(80px,1.2fr)_70px_70px] gap-3 text-[11px] text-mute">
                  <span>Étape</span>
                  <span />
                  <span className="text-right">médiane</span>
                  <span className="text-right">p95</span>
                </div>
                <ul className="flex flex-col gap-2.5">
                  {TRACE_STEPS.map((s) => (
                    <PctRow key={s.key} label={s.label} p={m.steps[s.key] ?? { p50: null, p95: null, n: 0 }} max={stepMax} />
                  ))}
                </ul>
                <div className="mt-5 grid gap-3 border-t border-line-soft pt-4 sm:grid-cols-2">
                  <div className="flex flex-col gap-1">
                    <p className="eyebrow">Réponse du cache</p>
                    <p className="num text-sm text-fg">
                      1er mot {fmtMs(m.ttftHits.p50)} · total {fmtMs(m.totalHits.p50)}
                    </p>
                    <p className="text-[11px] text-mute">{fmtInt(m.ttftHits.n)} question(s)</p>
                  </div>
                  <div className="flex flex-col gap-1">
                    <p className="eyebrow">Réponse calculée</p>
                    <p className="num text-sm text-fg">
                      1er mot {fmtMs(m.ttftMisses.p50)} · total {fmtMs(m.totalMisses.p50)}
                    </p>
                    <p className="text-[11px] text-mute">{fmtInt(m.ttftMisses.n)} question(s)</p>
                  </div>
                </div>
              </>
            )}
          </div>
        </Panel>

        <Panel>
          <PanelHeader title="Services" icon={<Activity className="h-4 w-4 text-mute" aria-hidden />} />
          {health.error && <ErrorState message={`API injoignable (${health.error}).`} onRetry={health.reload} />}
          {!h && health.loading && <LoadingBlock lines={5} />}
          {h && (
            <ul>
              <ServiceRow name="API FastAPI" value={h.status === "ok" ? "opérationnelle" : "dégradée"} ok={h.status === "ok"} />
              <ServiceRow name="PostgreSQL" value={h.postgres} ok={h.postgres === "ok"} />
              <ServiceRow name="Qdrant (index vectoriel)" value={h.qdrant} ok={h.qdrant === "ok"} />
              <ServiceRow name="Moteur RAG chargé" value={h.ragLoaded ? "oui" : "pas encore"} ok={h.ragLoaded} />
              <ServiceRow name="Fournisseur LLM" value={h.llmProvider} ok />
              {m && (
                <>
                  <ServiceRow
                    name="Cache sémantique"
                    value={m.cache.enabled ? `${m.cache.backend ?? "?"}${m.cache.reachable === false ? " · injoignable" : ""}` : "désactivé"}
                    ok={m.cache.enabled ? m.cache.reachable !== false : null}
                  />
                  <ServiceRow name="Export Langfuse" value={m.langfuse ? "activé" : "désactivé"} ok={m.langfuse ? true : null} />
                </>
              )}
            </ul>
          )}
        </Panel>
      </div>

      <Panel>
        <PanelHeader title="Dernières questions" subtitle="Cliquer une ligne pour l'inspecter dans RAG Studio" />
        {traces.error && <ErrorState message={traces.error} onRetry={traces.reload} />}
        {!traces.data && traces.loading && <LoadingBlock lines={6} />}
        {traces.data && traces.data.length === 0 && (
          <EmptyState icon={<Activity className="h-5 w-5" />} title="Aucune question tracée">
            Posez une question au Copilote : elle apparaîtra ici avec le temps de chaque étape.
          </EmptyState>
        )}
        {traces.data && traces.data.length > 0 && (
          <div className="overflow-x-auto">
            <table className="data-table min-w-[760px]">
              <thead>
                <tr>
                  <th scope="col">Heure</th>
                  <th scope="col">Question</th>
                  <th scope="col">Type</th>
                  <th scope="col">Cache</th>
                  <th scope="col" className="text-right">
                    1er mot
                  </th>
                  <th scope="col" className="text-right">
                    Total
                  </th>
                  <th scope="col">Statut</th>
                </tr>
              </thead>
              <tbody>
                {traces.data.map((t) => (
                  <tr key={t.traceId}>
                    <td className="num whitespace-nowrap text-fg-3">{fmtClock(t.startedAt)}</td>
                    <td className="max-w-[420px]">
                      <Link href={`/rag-studio?trace=${encodeURIComponent(t.traceId)}`} className="block truncate text-fg hover:text-brand-fg" title={t.question}>
                        {t.question}
                      </Link>
                    </td>
                    <td className="text-fg-3">{t.answerKind === "sql" ? "chiffres" : t.answerKind === "doc" ? "documentation" : (t.answerKind ?? "—")}</td>
                    <td>{t.cacheKind ? <Chip tone="cyan">{t.cacheKind === "semantic" ? "sémantique" : "exact"}</Chip> : <span className="text-mute">—</span>}</td>
                    <td className="num text-right text-fg">{fmtMs(t.ttftMs)}</td>
                    <td className={cn("num text-right", (t.totalMs ?? 0) > (m?.targets.totalP95Ms ?? 3500) ? "text-warn-fg" : "text-fg")}>{fmtMs(t.totalMs)}</td>
                    <td>
                      {t.status === "ok" ? (
                        <Chip tone="ok">réussie</Chip>
                      ) : t.status === "cancelled" ? (
                        <Chip>arrêtée</Chip>
                      ) : (
                        <Chip tone="bad" title={t.errorStage ?? undefined}>
                          erreur
                        </Chip>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </Page>
  );
}
