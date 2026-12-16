"use client";

import { useEffect, useState } from "react";

import { HEALTH_URL } from "@/lib/config";

export interface ApiHealth {
  state: "checking" | "ok" | "degraded" | "down";
  detail: string;
}

/** Interroge GET /health toutes les 30 s : pastille d'état réelle dans l'en-tête. */
export function useApiHealth(intervalMs = 30_000): ApiHealth {
  const [health, setHealth] = useState<ApiHealth>({ state: "checking", detail: "Vérification de l'API..." });

  useEffect(() => {
    let cancelled = false;
    const check = async () => {
      try {
        const res = await fetch(HEALTH_URL, { cache: "no-store" });
        const body = (await res.json()) as Partial<Record<"status" | "postgres" | "qdrant" | "llm_provider", string>> & {
          rag_loaded?: boolean;
        };
        if (cancelled) return;
        const detail = `PostgreSQL : ${body.postgres ?? "?"} · Qdrant : ${body.qdrant ?? "?"} · RAG chargé : ${
          body.rag_loaded ? "oui" : "non"
        } · LLM : ${body.llm_provider ?? "?"}`;
        setHealth({ state: body.status === "ok" ? "ok" : "degraded", detail });
      } catch {
        if (!cancelled) setHealth({ state: "down", detail: `API injoignable (${HEALTH_URL})` });
      }
    };
    void check();
    const timer = setInterval(() => void check(), intervalMs);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [intervalMs]);

  return health;
}
