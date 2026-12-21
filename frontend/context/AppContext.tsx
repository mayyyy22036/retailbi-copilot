"use client";

/**
 * État partagé par tous les écrans : la conversation du Copilote (elle survit à la navigation, et RAG Studio
 * inspecte sa dernière réponse) et les réglages de l'utilisatrice (gardés dans le navigateur).
 */

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { useChatStream, type UseChatStream } from "@/hooks/useChatStream";
import { CHAT_STREAM_URL } from "@/lib/config";

export interface Settings {
  /** Nombre d'extraits envoyés au modèle (top_k du corps de la requête, 1 à 20). */
  topK: number;
  /** Ouvrir par défaut la requête SQL et les sources dans les rapports. */
  showTechnical: boolean;
}

const DEFAULT_SETTINGS: Settings = { topK: 5, showTechnical: false };
const STORAGE_KEY = "retail-intelligence.settings";

interface AppContextValue {
  chat: UseChatStream;
  sessionId: string;
  newSession: () => void;
  settings: Settings;
  updateSettings: (patch: Partial<Settings>) => void;
  /** Question à envoyer en arrivant sur le Copilote (recherche globale, boutons « Demander au Copilote »). */
  pendingPrompt: string | null;
  setPendingPrompt: (prompt: string | null) => void;
}

const AppContext = createContext<AppContextValue | null>(null);

const makeSessionId = () => `session-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

function readSettings(): Settings {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_SETTINGS;
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null) return DEFAULT_SETTINGS;
    const p = parsed as Partial<Record<keyof Settings, unknown>>;
    return {
      topK: typeof p.topK === "number" && p.topK >= 1 && p.topK <= 20 ? Math.round(p.topK) : DEFAULT_SETTINGS.topK,
      showTechnical: typeof p.showTechnical === "boolean" ? p.showTechnical : DEFAULT_SETTINGS.showTechnical,
    };
  } catch {
    return DEFAULT_SETTINGS;
  }
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS);
  const [sessionId, setSessionId] = useState("default-session");
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);

  useEffect(() => {
    setSettings(readSettings());
    setSessionId(makeSessionId());
  }, []);

  const chat = useChatStream(CHAT_STREAM_URL, sessionId, settings.topK);
  const { clear, isBusy } = chat;

  const updateSettings = useCallback((patch: Partial<Settings>) => {
    setSettings((prev) => {
      const next = { ...prev, ...patch };
      try {
        window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      } catch {
        /* stockage indisponible : réglage gardé pour la session */
      }
      return next;
    });
  }, []);

  /** Nouvelle analyse : conversation vidée ET nouvelle session côté API (les relances repartent de zéro). */
  const newSession = useCallback(() => {
    if (isBusy) return;
    clear();
    setSessionId(makeSessionId());
  }, [clear, isBusy]);

  const value = useMemo(
    () => ({ chat, sessionId, newSession, settings, updateSettings, pendingPrompt, setPendingPrompt }),
    [chat, sessionId, newSession, settings, updateSettings, pendingPrompt],
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp doit être utilisé dans <AppProvider>");
  return ctx;
}
