import type { Metadata } from "next";

import { MonitoringScreen } from "@/components/monitoring/MonitoringScreen";

export const metadata: Metadata = { title: "Monitoring" };

export default function Page() {
  return <MonitoringScreen />;
}
