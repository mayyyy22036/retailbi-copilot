import type { Metadata } from "next";
import type { ReactNode } from "react";

import "@fontsource-variable/inter";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import "./globals.css";

import { Sidebar } from "@/components/shell/Sidebar";
import { Topbar } from "@/components/shell/Topbar";
import { AppProvider } from "@/context/AppContext";

export const metadata: Metadata = {
  title: { default: "Retail Intelligence", template: "%s · Retail Intelligence" },
  description: "Copilote BI : tableaux de bord, questions en langage naturel, RAG hybride et Text-to-SQL avec sources.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="fr" className="bg-bg">
      <body>
        <AppProvider>
          <div className="flex min-h-screen flex-col md:flex-row">
            <Sidebar />
            <div className="flex min-w-0 flex-1 flex-col">
              <Topbar />
              <main id="contenu" className="flex min-w-0 flex-1 flex-col">
                {children}
              </main>
            </div>
          </div>
        </AppProvider>
      </body>
    </html>
  );
}
