import type { Metadata } from "next";

import { DataExplorerScreen } from "@/components/data/DataExplorerScreen";

export const metadata: Metadata = { title: "Data Explorer" };

export default function Page() {
  return <DataExplorerScreen />;
}
