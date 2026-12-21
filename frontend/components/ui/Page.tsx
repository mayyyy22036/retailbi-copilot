import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

/** Conteneur d'un écran : marges, largeur maximale, espacement vertical constant. */
export function Page({ children, className, wide = false }: { children: ReactNode; className?: string; wide?: boolean }) {
  return (
    <div className={cn("flex w-full flex-col gap-5 px-7 pb-12 pt-6", wide ? "max-w-[1600px]" : "max-w-[1400px]", className)}>{children}</div>
  );
}
