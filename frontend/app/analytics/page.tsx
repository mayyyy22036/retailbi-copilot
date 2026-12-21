import type { Metadata } from "next";

import { AnalyticsLabScreen } from "@/components/analytics/AnalyticsLabScreen";

export const metadata: Metadata = { title: "Analytics Lab" };

export default function Page() {
  return <AnalyticsLabScreen />;
}
