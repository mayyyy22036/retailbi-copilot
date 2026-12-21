import { Suspense } from "react";
import type { Metadata } from "next";

import { RagStudioScreen } from "@/components/rag/RagStudioScreen";

export const metadata: Metadata = { title: "RAG Studio" };

export default function Page() {
  // useSearchParams (?trace=...) exige une frontière Suspense pour le rendu statique.
  return (
    <Suspense>
      <RagStudioScreen />
    </Suspense>
  );
}
