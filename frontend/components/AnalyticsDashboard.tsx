"use client";

/**
 * Bandeau télémétrique (template du prof, adapté) : TTFT, latence totale, débit, confiance RAG,
 * + latence par étape (dense Qdrant, BM25, Cross-Encoder, SQL, LLM).
 * Toutes les valeurs viennent de la dernière réponse réelle : rien n'est simulé.
 */

import { memo, type ReactNode } from "react";
import { Activity, AlertTriangle, Clock, Database, Gauge } from "lucide-react";

import { cn } from "@/lib/cn";
import { confidenceLevel } from "@/lib/citations";
import { STAGE_LABELS, fmtMs } from "@/lib/format";

export interface AnalyticsDashboardProps {
  ttftMs?: number;
  totalLatencyMs?: number;
  tokenCount: number;
  /** Entre 0 et 1 ; null si aucune source n'a de score (réponse SQL seule, pas de reranker). */
  averageConfidence: number | null;
  serverTtftMs?: number | null;
  stageTimings?: Record<string, number>;
  stopped?: boolean;
  /** Réponse chiffrée : la preuve est la requête SQL, la confiance RAG ne porte que sur le contexte. */
  answerKind?: "sql" | "doc";
  /** Scores calibrés sur le golden (scripts/calibrate_confidence.py) ou bruts. */
  calibrated?: boolean;
}

const CONFIDENCE = {
  high: { label: "Élevée", hint: "Cross-Encoder confiant", style: "border-emerald-200 bg-emerald-50 text-emerald-700", bar: "bg-emerald-500" },
  medium: { label: "Moyenne", hint: "Contexte partiel", style: "border-amber-200 bg-amber-50 text-amber-700", bar: "bg-amber-500" },
  low: { label: "Faible", hint: "Risque d'extrapolation : vérifiez les sources", style: "border-rose-200 bg-rose-50 text-rose-700", bar: "bg-rose-500" },
} as const;

// Détail mesuré par l'API. sql_llm_ms et answer_first_chunk_ms viennent du chronométrage de chaque appel LLM ;
// sans eux (ancienne API), on retombe sur sql_total_ms.
const STAGE_ORDER = [
  "encode_ms",
  "dense_ms",
  "sparse_ms",
  "rrf_ms",
  "rerank_ms",
  "sql_llm_ms",
  "sql_total_ms",
  "sql_exec_ms",
  "answer_first_chunk_ms",
  "answer_ms",
  "llm_quota_wait_ms",
] as const;

function Card({ icon, label, children, tone }: { icon: ReactNode; label: string; children: ReactNode; tone: string }) {
  return (
    <div className="flex items-center gap-3 rounded-xl border border-slate-100 bg-slate-50 p-3">
      <div className={cn("rounded-lg p-2.5", tone)}>{icon}</div>
      <div className="min-w-0">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">{label}</p>
        {children}
      </div>
    </div>
  );
}

export const AnalyticsDashboard = memo(function AnalyticsDashboard({
  ttftMs,
  totalLatencyMs,
  tokenCount,
  averageConfidence,
  serverTtftMs,
  stageTimings,
  stopped = false,
  answerKind,
  calibrated = false,
}: AnalyticsDashboardProps) {
  // Débit mesuré pendant la génération seulement (après le 1er token), pas pendant la recherche.
  const generationMs = totalLatencyMs !== undefined && ttftMs !== undefined ? totalLatencyMs - ttftMs : 0;
  const tokenSpeed = generationMs > 0 && tokenCount > 1 ? Math.round(((tokenCount - 1) / (generationMs / 1000)) * 10) / 10 : 0;
  const conf = averageConfidence !== null ? CONFIDENCE[confidenceLevel(averageConfidence)] : null;
  const hasLlmDetail = typeof stageTimings?.sql_llm_ms === "number";
  const stages = STAGE_ORDER.flatMap((key) => {
    if (key === "sql_total_ms" && hasLlmDetail) return [];
    const value = stageTimings?.[key];
    return typeof value === "number" ? [{ key, label: STAGE_LABELS[key] ?? key, value }] : [];
  });
  const maxStage = Math.max(1, ...stages.map((s) => s.value));

  return (
    <section aria-label="Télémétrie de la dernière réponse" className="space-y-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Card icon={<Clock className="h-5 w-5" />} label="TTFT (navigateur)" tone="bg-blue-100 text-blue-700">
          <p className="font-mono text-lg font-bold">{fmtMs(ttftMs)}</p>
          {typeof serverTtftMs === "number" && <p className="text-[10px] text-slate-500">API : {fmtMs(serverTtftMs)}</p>}
        </Card>
        <Card icon={<Activity className="h-5 w-5" />} label="Latence totale" tone="bg-indigo-100 text-indigo-700">
          <p className="font-mono text-lg font-bold">{fmtMs(totalLatencyMs)}</p>
          {stopped && <p className="text-[10px] font-semibold text-rose-600">interrompue (Stop)</p>}
        </Card>
        <Card icon={<Gauge className="h-5 w-5" />} label="Débit" tone="bg-emerald-100 text-emerald-700">
          <p className="font-mono text-lg font-bold">
            {tokenSpeed} <span className="text-xs font-normal text-slate-500">tok/s</span>
          </p>
          <p className="text-[10px] text-slate-500">{tokenCount} paquets « token » reçus</p>
        </Card>
        <Card
          icon={<Database className="h-5 w-5" />}
          label={answerKind === "sql" ? "Preuve" : calibrated ? "Confiance RAG (calibrée)" : "Confiance RAG (brute)"}
          tone="bg-amber-100 text-amber-700"
        >
          {answerKind === "sql" ? (
            <>
              <span className="rounded-full border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-xs font-semibold text-indigo-700">
                Requête SQL exécutée
              </span>
              <p className="mt-1 text-[10px] text-slate-500">
                Chiffres issus de PostgreSQL ; contexte RAG : {averageConfidence !== null ? `${Math.round(averageConfidence * 100)} %` : "n/a"}
              </p>
            </>
          ) : conf && averageConfidence !== null ? (
            <>
              <div className="flex items-center gap-1.5">
                <span className="font-mono text-base font-bold">{Math.round(averageConfidence * 100)} %</span>
                <span className={cn("rounded-full border px-2 py-0.5 text-[10px] font-semibold", conf.style)}>{conf.label}</span>
              </div>
              <div className="mt-1 h-1.5 w-28 overflow-hidden rounded-full bg-slate-200" aria-hidden>
                <div className={cn("h-full rounded-full", conf.bar)} style={{ width: `${Math.max(3, averageConfidence * 100)}%` }} />
              </div>
            </>
          ) : (
            <p className="font-mono text-base font-bold text-slate-400">n/a</p>
          )}
        </Card>
      </div>

      {conf && averageConfidence !== null && answerKind !== "sql" && confidenceLevel(averageConfidence) === "low" && (
        <p className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden /> {conf.hint}.
        </p>
      )}

      {stages.length > 0 && (
        <details className="group">
          <summary className="cursor-pointer list-none text-[11px] font-semibold uppercase tracking-wider text-slate-500 hover:text-slate-700">
            <span className="inline-block transition group-open:rotate-90">›</span> Latence par étape (API)
          </summary>
          <ul className="mt-1.5 space-y-1">
            {stages.map((s) => (
              <li key={s.key} className="grid grid-cols-[minmax(0,16rem)_1fr_4.5rem] items-center gap-2 text-xs" title={`${s.label} : ${fmtMs(s.value)}`}>
                <span className={cn("truncate", s.key === "llm_quota_wait_ms" ? "pl-3 text-rose-700" : "text-slate-600")}>
                  {s.label}
                  {s.key === "sql_llm_ms" && stageTimings?.sql_llm_calls ? ` (${stageTimings.sql_llm_calls} appel${stageTimings.sql_llm_calls > 1 ? "s" : ""})` : ""}
                </span>
                <span className="h-2.5 rounded bg-slate-100">
                  <span className={cn("block h-full rounded", s.key === "llm_quota_wait_ms" ? "bg-rose-400" : "bg-blue-500")} style={{ width: `${Math.max(1, (s.value / maxStage) * 100)}%` }} />
                </span>
                <span className="text-right font-mono text-slate-700">{fmtMs(s.value)}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
});
