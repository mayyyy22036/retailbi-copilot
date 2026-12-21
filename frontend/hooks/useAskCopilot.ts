"use client";

import { useCallback } from "react";
import { useRouter } from "next/navigation";

import { useApp } from "@/context/AppContext";

/** « Demander au Copilote » depuis n'importe quel écran : la question est envoyée en arrivant sur /copilote. */
export function useAskCopilot(): (prompt: string) => void {
  const router = useRouter();
  const { setPendingPrompt } = useApp();
  return useCallback(
    (prompt: string) => {
      setPendingPrompt(prompt);
      router.push("/copilote");
    },
    [router, setPendingPrompt],
  );
}
