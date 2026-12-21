"use client";

/**
 * Panneau « Alertes de rupture » (US-16) : articles dont la couverture de stock prévue passe sous le seuil.
 * Le seuil (jours) se règle ici ; « Expliquer » envoie la question au chat, qui répond en streaming avec la
 * requête SQL, les chiffres, la prévision et les sources (US-22). Le stock est SYNTHÉTIQUE : c'est affiché.
 *
 * Branché dans Analytics Lab (ancre #alertes) : « Expliquer » ouvre le Copilote avec la question.
 */

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Loader2, RefreshCw } from "lucide-react";

import { cn } from "@/lib/cn";
import {
  type AlertLevel,
  type AlertsResponse,
  explainPrompt,
  fetchAlerts,
  formatDaily,
  formatDays,
} from "@/lib/analytics";

const LEVEL_STYLE: Record<AlertLevel, { label: string; className: string }> = {
  rupture: { label: "Rupture", className: "bg-bad-bg text-bad-fg" },
  critique: { label: "Critique", className: "bg-warn-bg text-warn-fg" },
  alerte: { label: "Alerte", className: "bg-[#121A2B] text-fg-2" },
};
const THRESHOLDS = [3, 7, 14, 21];

interface AlertsPanelProps {
  onExplain: (prompt: string) => void;
  disabled?: boolean;
  defaultThreshold?: number;
}

export function AlertsPanel({ onExplain, disabled = false, defaultThreshold = 7 }: AlertsPanelProps) {
  const [threshold, setThreshold] = useState(defaultThreshold);
  const [data, setData] = useState<AlertsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  const reload = useCallback(() => setReloadKey((k) => k + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    fetchAlerts(threshold, 20, controller.signal)
      .then(setData)
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Erreur inconnue");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [threshold, reloadKey]);

  return (
    <section id="alertes" aria-labelledby="alerts-title" className="panel min-w-0 scroll-mt-20">
      <header className="panel-head justify-start">
        <AlertTriangle className="h-4 w-4 text-warn-fg" aria-hidden />
        <h2 id="alerts-title" className="panel-title">
          Alertes de rupture
        </h2>
        {data && (
          <span className="chip num bg-[#121A2B] text-fg-3">
            {data.alert_count} / {data.tracked_articles} articles
          </span>
        )}
        <label className="ml-auto flex items-center gap-1.5 text-xs text-mute">
          Seuil
          <select
            value={threshold}
            onChange={(e) => setThreshold(Number(e.target.value))}
            className="h-7 rounded-ctl border border-line-strong bg-sunk px-1.5 text-xs text-fg"
          >
            {THRESHOLDS.map((t) => (
              <option key={t} value={t}>
                {t} jours
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          onClick={reload}
          className="icon-btn h-7 w-7"
          aria-label="Actualiser les alertes"
        >
          {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
        </button>
      </header>

      {error && <p role="alert" className="px-[18px] py-3 text-sm text-bad-fg">Alertes indisponibles ({error}).</p>}
      {!error && data && data.alerts.length === 0 && (
        <p className="px-[18px] py-3 text-sm text-mute">Aucun article sous {threshold} jours de couverture.</p>
      )}

      {data && data.alerts.length > 0 && (
        <div className="max-h-96 overflow-auto">
          <table className="data-table min-w-[640px]">
            <thead className="sticky top-0">
              <tr>
                <th scope="col">Article</th>
                <th scope="col">Niveau</th>
                <th scope="col" className="text-right">Stock simulé</th>
                <th scope="col" className="text-right">Ventes prévues</th>
                <th scope="col" className="text-right">Couverture</th>
                <th scope="col"><span className="sr-only">Action</span></th>
              </tr>
            </thead>
            <tbody>
              {data.alerts.map((alert) => (
                <tr key={alert.article_id}>
                  <td>
                    <div className="font-medium text-fg">{alert.name}</div>
                    <div className="text-xs font-normal text-mute">
                      {alert.article_id} · {alert.category} · {alert.colour}
                    </div>
                  </td>
                  <td>
                    <span
                      className={cn(
                        "chip",
                        LEVEL_STYLE[alert.level].className,
                      )}
                    >
                      {LEVEL_STYLE[alert.level].label}
                    </span>
                  </td>
                  <td className="num text-right text-fg">{alert.stock_estimated}</td>
                  <td className="num text-right text-fg">{formatDaily(alert.forecast_daily)}</td>
                  <td className="num text-right text-fg">
                    {alert.level === "rupture" ? "0 j" : formatDays(alert.coverage_days)}
                  </td>
                  <td className="text-right">
                    <button
                      type="button"
                      disabled={disabled}
                      onClick={() => onExplain(explainPrompt(alert))}
                      className="btn btn-ai h-7 text-xs"
                    >
                      Expliquer
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {data && (
        <footer className="border-t border-line-soft px-[18px] py-2.5 text-xs text-mute">
          Données au {data.reference_date} · stock <strong className="font-semibold text-warn-fg">synthétique</strong> (généré, H&amp;M ne publie pas de stock)
          · la décision de réapprovisionner reste humaine.
        </footer>
      )}
    </section>
  );
}
