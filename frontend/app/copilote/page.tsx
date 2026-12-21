import type { Metadata } from "next";

import { CopilotScreen } from "./CopilotScreen";

export const metadata: Metadata = { title: "Copilote IA" };

export default function CopilotePage() {
  return <CopilotScreen />;
}
