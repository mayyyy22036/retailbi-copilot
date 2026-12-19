"use client";

/**
 * Panneau « Alertes de rupture » (US-16) : articles dont la couverture de stock prévue passe sous le seuil.
 * Le seuil (jours) se règle ici ; « Expliquer » envoie la question au chat, qui répond en streaming avec la
 * requête SQL, les chiffres, la prévision et les sources (US-22). Le stock est SYNTHÉTIQUE : c'est affiché.
 *
 * Intégration (ChatWindow.tsx) :  <AlertsPanel onExplain={sendMessage} disabled={isBusy} />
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
  rupture: { label: "Rupture", className: "bg-rose-100 text-rose-800 ring-rose-200" },
  critique: { label: "Critique", className: "bg-orange-100 text-orange-800 ring-orange-200" },
  alerte: { label: "Alerte", className: "bg-amber-50 text-amber-800 ring-amber-200" },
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
    <section aria-labelledby="alerts-title" className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <header className="flex flex-wrap items-center gap-2 border-b border-slate-100 px-4 py-3">
        <AlertTriangle className="h-4 w-4 text-orange-500" aria-hidden />
        <h2 id="alerts-title" className="text-sm font-semibold text-slate-800">
          Alertes de rupture
        </h2>
        {data && (
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">
            {data.alert_count} / {data.tracked_articles} articles
          </span>
        )}
        <label className="ml-auto flex items-center gap-1 text-xs text-slate-500">
          Seuil
          <select
            value={threshold}
            onChange={(e) => setThreshold(Number(e.target.value))}
            className="rounded-md border border-slate-200 bg-white px-1.5 py-0.5 text-xs text-slate-700"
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
          className="rounded-md p-1 text-slate-500 hover:bg-slate-100"
          aria-label="Actualiser les alertes"
        >
          {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
        </button>
      </header>

      {error && <p className="px-4 py-3 text-sm text-rose-700">Alertes indisponibles ({error}).</p>}
      {!error && data && data.alerts.length === 0 && (
        <p className="px-4 py-3 text-sm text-slate-500">Aucun article sous {threshold} jours de couverture.</p>
      )}

      {data && data.alerts.length > 0 && (
        <div className="max-h-80 overflow-auto">
          <table className="w-full text-left text-sm">
            <thead className="sticky top-0 bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2 font-medium">Article</th>
                <th className="px-2 py-2 font-medium">Niveau</th>
                <th className="px-2 py-2 text-right font-medium">Stock</th>
                <th className="px-2 py-2 text-right font-medium">Ventes prévues</th>
                <th className="px-2 py-2 text-right font-medium">Couverture</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.alerts.map((alert) => (
                <tr key={alert.article_id} className="hover:bg-slate-50">
                  <td className="px-4 py-2">
                    <div className="font-medium text-slate-800">{alert.name}</div>
                    <div className="text-xs text-slate-500">
                      {alert.article_id} · {alert.category} · {alert.colour}
                    </div>
                  </td>
                  <td className="px-2 py-2">
                    <span
                      className={cn(
                        "rounded-full px-2 py-0.5 text-xs font-medium ring-1",
                        LEVEL_STYLE[alert.level].className,
                      )}
                    >
                      {LEVEL_STYLE[alert.level].label}
                    </span>
                  </td>
                  <td className="px-2 py-2 text-right tabular-nums">{alert.stock_estimated}</td>
                  <td className="px-2 py-2 text-right tabular-nums">{formatDaily(alert.forecast_daily)}</td>
                  <td className="px-2 py-2 text-right tabular-nums">
                    {alert.level === "rupture" ? "0 j" : formatDays(alert.coverage_days)}
                  </td>
                  <td className="px-4 py-2 text-right">
                    <button
                      type="button"
                      disabled={disabled}
                      onClick={() => onExplain(explainPrompt(alert))}
                      className="rounded-md border border-slate-200 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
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
        <footer className="border-t border-slate-100 px-4 py-2 text-xs text-slate-500">
          Données au {data.reference_date} · stock <strong>synthétique</strong> (généré, H&amp;M ne publie pas de stock)
          · la décision de réapprovisionner reste humaine.
        </footer>
      )}
    </section>
  );
}
