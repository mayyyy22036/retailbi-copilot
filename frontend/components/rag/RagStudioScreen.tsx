"use client";

/**
 * RAG Studio : le parcours d'une question dans le pipeline (cache, encodage, recherche dense et BM25, fusion RRF,
 * reranking, contexte, SQL, exécution, rédaction), avec le temps de chaque étape et les scores des passages.
 * Source : la dernière réponse du Copilote (détail complet, scores compris) ou une trace de /api/v1/metrics/traces.
 */

import { useCallback, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ChevronRight, GitBranch, Sparkles } from "lucide-react";

import { AnswerText } from "@/components/AnswerText";
import { SourceDrawer } from "@/components/SourceDrawer";
import { ResultTable, SqlCode } from "@/components/SqlResultPanel";
import { Page } from "@/components/ui/Page";
import { Chip, EmptyState, ErrorState, LoadingBlock, PageHeader, Panel, PanelHeader } from "@/components/ui/primitives";
import { useApp } from "@/context/AppContext";
import { useAsync } from "@/hooks/useAsync";
import { getTraces, type TraceSummary } from "@/lib/api";
import { averageConfidence } from "@/lib/citations";
import { cn } from "@/lib/cn";
import { fmtClock, fmtInt, fmtMs, fmtPercent } from "@/lib/format";
import type { ChatMessage, ChunkCitation, DocumentMetadata } from "@/lib/types";

type StepKey = "question" | "cache" | "encode" | "dense" | "bm25" | "rrf" | "rerank" | "sql" | "exec" | "answer";

const STEPS: { key: StepKey; label: string; tech: string }[] = [
  { key: "question", label: "Question", tech: "texte reçu" },
  { key: "cache", label: "Cache sémantique", tech: "Redis + bge-m3" },
  { key: "encode", label: "Compréhension", tech: "encodage bge-m3" },
  { key: "dense", label: "Recherche dense", tech: "Qdrant, cosinus" },
  { key: "bm25", label: "Recherche lexicale", tech: "BM25" },
  { key: "rrf", label: "Fusion", tech: "RRF" },
  { key: "rerank", label: "Reranking", tech: "Cross-Encoder" },
  { key: "sql", label: "Génération SQL", tech: "moteur d'analyse / LLM" },
  { key: "exec", label: "Exécution", tech: "PostgreSQL lecture seule" },
  { key: "answer", label: "Réponse", tech: "rédaction LLM, streaming" },
];

const RETRIEVAL: StepKey[] = ["encode", "dense", "bm25", "rrf", "rerank"];

interface Run {
  source: "chat" | "trace";
  question: string;
  answer: string;
  answerKind: string | null;
  times: Partial<Record<StepKey, number>>;
  /** Étapes regroupées dans la trace (recherche hybride mesurée d'un bloc). */
  grouped?: boolean;
  cache: { hit: boolean; kind?: string | null; similarity?: number | null };
  ttftMs: number | null;
  totalMs: number | null;
  tokens: number | null;
  citations: ChunkCitation[];
  message?: ChatMessage;
  sql: string | null;
  rowCount: number | null;
  status: string;
}

function fromMessage(question: string, m: ChatMessage): Run {
  const t = m.telemetry;
  const r = t?.retrievalTimings ?? {};
  const s = t?.stageTimings ?? {};
  const pick = (...vals: (number | undefined)[]) => vals.find((v) => typeof v === "number");
  return {
    source: "chat",
    question,
    answer: m.content,
    answerKind: m.answerKind ?? null,
    times: {
      encode: r.encode_ms,
      dense: r.dense_ms,
      bm25: r.sparse_ms,
      rrf: r.rrf_ms,
      rerank: r.rerank_ms,
      sql: pick(s.sql_llm_ms, s.sql_total_ms),
      exec: s.sql_exec_ms,
      answer: pick(s.answer_ms),
    },
    cache: { hit: t?.cache?.hit === true, kind: t?.cache?.kind, similarity: t?.cache?.similarity },
    ttftMs: t?.clientTtftMs ?? null,
    totalMs: t?.clientTotalMs ?? null,
    tokens: t?.usage ? t.usage.inputTokens + t.usage.outputTokens : null,
    citations: m.citations ?? [],
    message: m,
    sql: m.sqlResult?.sql ?? null,
    rowCount: m.sqlResult?.rowCount ?? null,
    status: m.status ?? "done",
  };
}

function fromTrace(t: TraceSummary): Run {
  return {
    source: "trace",
    question: t.question,
    answer: t.answer,
    answerKind: t.answerKind,
    times: {
      cache: t.steps.cache_lookup,
      encode: t.steps.embedding,
      rrf: t.steps.retrieval,
      rerank: t.steps.rerank,
      sql: t.steps.sql_generation,
      exec: t.steps.sql_execution,
      answer: t.steps.synthesis,
    },
    grouped: true,
    cache: { hit: t.cacheKind !== null, kind: t.cacheKind, similarity: t.cacheSimilarity },
    ttftMs: t.ttftMs,
    totalMs: t.totalMs,
    tokens: t.inputTokens + t.outputTokens,
    citations: [],
    sql: t.sql,
    rowCount: t.rowCount,
    status: t.status,
  };
}

function stepState(run: Run, key: StepKey): "done" | "skipped" | "cached" {
  if (key === "question") return "done";
  if (run.cache.hit) return key === "cache" || key === "answer" ? "cached" : "skipped";
  if (key === "cache") return run.times.cache !== undefined ? "done" : "skipped";
  if ((key === "sql" || key === "exec") && !run.sql && run.times[key] === undefined) return "skipped";
  if (run.grouped && (key === "dense" || key === "bm25")) return run.times.rrf !== undefined ? "done" : "skipped";
  if (RETRIEVAL.includes(key) && run.times[key] === undefined && run.citations.length === 0 && !run.grouped) return "skipped";
  return "done";
}

const SCORE_COLS: { key: string; label: string }[] = [
  { key: "cosine", label: "Dense" },
  { key: "bm25", label: "BM25" },
  { key: "rrf", label: "RRF" },
  { key: "cross", label: "Cross-Encoder" },
];

function PassagesTable({ citations, onOpen }: { citations: ChunkCitation[]; onOpen: (c: ChunkCitation) => void }) {
  const docs = citations.filter((c): c is ChunkCitation & { metadata: DocumentMetadata } => c.metadata.kind === "document");
  if (docs.length === 0) return <p className="text-[12.5px] text-mute">Aucun passage de documentation pour cette réponse (réponse chiffrée ou cache).</p>;
  return (
    <div className="overflow-x-auto rounded-ctl border border-line">
      <table className="data-table min-w-[680px]">
        <thead>
          <tr>
            <th scope="col">#</th>
            <th scope="col">Document · section</th>
            {SCORE_COLS.map((c) => (
              <th key={c.key} scope="col" className="text-right">
                {c.label}
              </th>
            ))}
            <th scope="col" className="text-right">
              Pertinence
            </th>
          </tr>
        </thead>
        <tbody>
          {docs.map((c) => (
            <tr key={c.chunk_id + c.index} className="cursor-pointer" onClick={() => onOpen(c)}>
              <td className="num text-ai-fg">{c.index}</td>
              <td className="max-w-[320px]">
                <span className="block truncate text-fg">{c.document_id}</span>
                {c.metadata.section && <span className="block truncate text-xs font-normal text-mute">{c.metadata.section}</span>}
              </td>
              {SCORE_COLS.map((s) => (
                <td key={s.key} className="num text-right text-fg-2">
                  {typeof c.metadata.raw_scores?.[s.key] === "number" ? c.metadata.raw_scores[s.key]?.toFixed(3) : "—"}
                </td>
              ))}
              <td className="num text-right text-fg">{fmtPercent(c.score)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function RagStudioScreen() {
  const params = useSearchParams();
  const { chat } = useApp();
  const traces = useAsync((s) => getTraces(30, s), []);
  const [picked, setPicked] = useState<string | null>(params?.get("trace") ?? null);
  const [step, setStep] = useState<StepKey>("rerank");
  const [drawer, setDrawer] = useState<ChunkCitation | null>(null);
  const closeDrawer = useCallback(() => setDrawer(null), []);

  const chatRun = useMemo(() => {
    const msgs = chat.messages;
    for (let i = msgs.length - 1; i >= 0; i--) {
      const m = msgs[i];
      if (m?.role === "assistant" && m.status !== "streaming") {
        const q = msgs[i - 1];
        return fromMessage(q?.role === "user" ? q.content : "", m);
      }
    }
    return null;
  }, [chat.messages]);

  const chatTraceId = chatRun?.message?.telemetry?.traceId ?? null;
  const run = useMemo(() => {
    if (picked && picked !== chatTraceId) {
      const t = traces.data?.find((x) => x.traceId === picked);
      if (t) return fromTrace(t);
    }
    return chatRun ?? (traces.data?.[0] ? fromTrace(traces.data[0]) : null);
  }, [picked, chatTraceId, chatRun, traces.data]);

  const maxMs = run ? Math.max(1, ...Object.values(run.times).filter((v): v is number => typeof v === "number")) : 1;
  const confidence = run?.message ? averageConfidence(run.message.content, run.citations) : null;

  return (
    <Page wide>
      <PageHeader
        eyebrow="Copilote"
        title="RAG Studio"
        description="Ce qui se passe entre la question et la réponse : chaque étape, son temps et les passages retenus."
      />

      <div className="grid gap-4 xl:grid-cols-[280px_minmax(0,1fr)]">
        <Panel className="xl:max-h-[calc(100vh-180px)] xl:overflow-y-auto">
          <PanelHeader title="Questions" subtitle="La plus récente en haut" />
          <ul className="flex flex-col p-1.5">
            {chatRun && (
              <li>
                <button
                  type="button"
                  onClick={() => setPicked(null)}
                  className={cn(
                    "flex w-full flex-col gap-0.5 rounded-ctl px-3 py-2 text-left transition-colors hover:bg-hover",
                    run === chatRun && "bg-active",
                  )}
                >
                  <span className="flex items-center gap-1.5 text-[11px] text-ai-fg">
                    <Sparkles className="h-3 w-3" aria-hidden /> Dernière réponse du Copilote
                  </span>
                  <span className="truncate text-[12.5px] text-fg">{chatRun.question}</span>
                </button>
              </li>
            )}
            {traces.loading && !traces.data && <LoadingBlock lines={5} />}
            {traces.error && <ErrorState message={traces.error} onRetry={traces.reload} />}
            {traces.data?.map((t) => (
              <li key={t.traceId}>
                <button
                  type="button"
                  onClick={() => setPicked(t.traceId)}
                  className={cn(
                    "flex w-full flex-col gap-0.5 rounded-ctl px-3 py-2 text-left transition-colors hover:bg-hover",
                    run?.source === "trace" && picked === t.traceId && "bg-active",
                  )}
                >
                  <span className="truncate text-[12.5px] text-fg-2">{t.question}</span>
                  <span className="num text-[11px] text-mute">
                    {fmtClock(t.startedAt)} · {fmtMs(t.totalMs)}
                    {t.cacheKind ? " · cache" : ""}
                    {t.status !== "ok" ? ` · ${t.status === "error" ? "erreur" : "arrêtée"}` : ""}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </Panel>

        {!run ? (
          <Panel>
            <EmptyState
              icon={<GitBranch className="h-5 w-5" />}
              title="Aucune question à inspecter"
              action={
                <Link href="/copilote" className="btn btn-primary">
                  Ouvrir le Copilote
                </Link>
              }
            >
              Posez une question au Copilote : son parcours dans le pipeline s&apos;affichera ici.
            </EmptyState>
          </Panel>
        ) : (
          <div className="flex min-w-0 flex-col gap-4">
            <Panel>
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line-soft px-[18px] py-4">
                <div className="flex min-w-0 flex-col gap-1">
                  <p className="eyebrow">{run.source === "chat" ? "Dernière réponse du Copilote" : "Trace enregistrée"}</p>
                  <h2 className="text-[15px] font-semibold text-fg">{run.question || "(question non disponible)"}</h2>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {run.answerKind && <Chip tone="brand">{run.answerKind === "sql" ? "Chiffres (SQL)" : "Documentation (RAG)"}</Chip>}
                  {run.cache.hit && <Chip tone="cyan">cache {run.cache.kind === "semantic" ? "sémantique" : "exact"}</Chip>}
                  {run.status === "error" && <Chip tone="bad">erreur</Chip>}
                </div>
              </div>
              <dl className="grid grid-cols-2 border-b border-line-soft sm:grid-cols-5">
                {[
                  ["Premier mot", fmtMs(run.ttftMs)],
                  ["Total", fmtMs(run.totalMs)],
                  ["Passages", run.source === "chat" ? fmtInt(run.citations.filter((c) => c.metadata.kind === "document").length) : "—"],
                  ["Confiance", confidence !== null ? fmtPercent(confidence) : "—"],
                  ["Jetons (estimés)", run.tokens !== null ? fmtInt(run.tokens) : "—"],
                ].map(([k, v]) => (
                  <div key={k} className="-mb-px flex flex-col gap-1 border-b border-r border-line-soft px-[18px] py-3 sm:border-b-0">
                    <dt className="text-[11.5px] text-mute">{k}</dt>
                    <dd className="num text-[17px] font-semibold text-fg">{v}</dd>
                  </div>
                ))}
              </dl>

              <ol className="grid grid-cols-2 gap-2 p-[18px] sm:grid-cols-5" aria-label="Étapes du pipeline">
                {STEPS.map((s, i) => {
                  const state = stepState(run, s.key);
                  const ms = run.times[s.key];
                  const groupedNote = run.grouped && (s.key === "dense" || s.key === "bm25");
                  return (
                    <li key={s.key}>
                      <button
                        type="button"
                        onClick={() => setStep(s.key)}
                        aria-pressed={step === s.key}
                        className={cn(
                          "flex h-full w-full flex-col gap-1.5 rounded-ctl border px-3 py-2.5 text-left transition-colors",
                          step === s.key ? "border-brand bg-brand-soft/50" : "border-line hover:border-line-hover hover:bg-hover",
                          state === "skipped" && "opacity-45",
                        )}
                      >
                        <span className="flex items-center gap-1.5 text-[11px] text-mute">
                          <span className="num">{String(i + 1).padStart(2, "0")}</span>
                          {state === "cached" && <Chip tone="cyan">cache</Chip>}
                          {state === "skipped" && <span>non utilisée</span>}
                        </span>
                        <span className="text-[13px] font-medium text-fg">{s.label}</span>
                        <span className="truncate text-[11px] text-fg-3">{s.tech}</span>
                        <span className="num text-xs text-fg-2">{groupedNote ? "dans la fusion" : typeof ms === "number" ? fmtMs(ms) : "—"}</span>
                        {typeof ms === "number" && (
                          <span className="h-1 overflow-hidden rounded-full bg-[#141D30]" aria-hidden>
                            <span className="block h-full rounded-full bg-s1" style={{ width: `${Math.max(3, (ms / maxMs) * 100)}%` }} />
                          </span>
                        )}
                      </button>
                    </li>
                  );
                })}
              </ol>
            </Panel>

            <Panel>
              <PanelHeader
                title={
                  <span className="flex items-center gap-1.5">
                    {STEPS.find((s) => s.key === step)?.label} <ChevronRight className="h-3.5 w-3.5 text-mute" aria-hidden /> détail
                  </span>
                }
              />
              <div className="flex flex-col gap-3 p-[18px] text-[13px] text-fg-2">
                {step === "question" && <p className="text-fg">{run.question}</p>}
                {step === "cache" &&
                  (run.cache.hit ? (
                    <p>
                      Réponse reprise du cache ({run.cache.kind === "semantic" ? "question proche" : "même question"}
                      {typeof run.cache.similarity === "number" ? `, similarité ${fmtPercent(run.cache.similarity)}` : ""}) : aucune recherche ni appel au
                      modèle.
                    </p>
                  ) : (
                    <p>Pas de réponse en cache pour cette question : le pipeline complet a tourné.</p>
                  ))}
                {RETRIEVAL.includes(step) &&
                  (run.source === "chat" ? (
                    <>
                      <p className="text-[12.5px] text-fg-3">
                        Chaque passage est trouvé par la recherche dense (sens) et BM25 (mots), les deux classements sont fusionnés (RRF), puis le
                        Cross-Encoder les note. Cliquer une ligne pour lire le passage.
                      </p>
                      <PassagesTable citations={run.citations} onOpen={setDrawer} />
                    </>
                  ) : (
                    <p className="text-[12.5px] text-fg-3">
                      La trace garde les temps, pas les passages. Le détail des scores est disponible pour la dernière réponse du Copilote.
                    </p>
                  ))}
                {(step === "sql" || step === "exec") &&
                  (run.sql ? (
                    <>
                      <SqlCode sql={run.sql} />
                      {step === "exec" && run.message?.sqlResult && (
                        <div className="overflow-hidden rounded-ctl border border-line">
                          <ResultTable columns={run.message.sqlResult.columns} rows={run.message.sqlResult.rows} labels={run.message.sqlResult.labels} maxRows={10} />
                        </div>
                      )}
                      {run.rowCount !== null && <p className="text-xs text-mute">{fmtInt(run.rowCount)} ligne(s) renvoyée(s).</p>}
                    </>
                  ) : (
                    <p>Pas de requête SQL : la question portait sur la documentation.</p>
                  ))}
                {step === "answer" &&
                  (run.message ? (
                    <AnswerText text={run.message.content} citations={run.citations} onOpenCitation={setDrawer} showCursor={false} />
                  ) : (
                    <p className="whitespace-pre-wrap text-fg">{run.answer || "(réponse non conservée)"}</p>
                  ))}
              </div>
            </Panel>
          </div>
        )}
      </div>
      <SourceDrawer citation={drawer} onClose={closeDrawer} />
    </Page>
  );
}
