import type { Metadata } from "next";

import { ExecutiveScreen } from "@/components/dashboard/ExecutiveScreen";

export const metadata: Metadata = { title: "Vue exécutive" };

export default function Home() {
  return <ExecutiveScreen />;
}
