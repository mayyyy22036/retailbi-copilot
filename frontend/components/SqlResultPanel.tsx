"use client";

import { memo } from "react";
import { AlertTriangle, Table2 } from "lucide-react";

import { fmtCell } from "@/lib/format";
import type { JsonValue } from "@/lib/types";

interface SqlResultPanelProps {
  sql: string;
  tables: string[];
  columns: string[];
  rows: JsonValue[][];
  rowCount: number;
  synthetic: boolean;
  labels?: Record<string, string>;
  truncated?: boolean;
  maxRows?: number;
}

/** Requête validée + résultat : la preuve d'une réponse chiffrée. */
export const SqlResultPanel = memo(function SqlResultPanel({
  sql,
  tables,
  columns,
  rows,
  rowCount,
  synthetic,
  labels = {},
  truncated = false,
  maxRows = 10,
}: SqlResultPanelProps) {
  const shown = rows.slice(0, maxRows);
  return (
    <div className="space-y-2">
      <pre className="whitespace-pre-wrap break-words rounded-lg bg-slate-900 p-3 font-mono text-[11px] leading-relaxed text-slate-100">
        <code>{sql}</code>
      </pre>
      <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
        <Table2 className="h-3.5 w-3.5" aria-hidden />
        <span>
          Tables : <span className="font-mono text-slate-700">{tables.join(", ") || "?"}</span>
        </span>
        <span>· {rowCount.toLocaleString("fr-FR")} ligne(s)</span>
        {truncated && (
          <span className="inline-flex items-center gap-1 rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 font-semibold text-amber-800">
            <AlertTriangle className="h-3 w-3" aria-hidden /> Résultat tronqué (limite de lignes atteinte)
          </span>
        )}
        {synthetic && (
          <span className="inline-flex items-center gap-1 rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 font-semibold text-amber-800">
            <AlertTriangle className="h-3 w-3" aria-hidden /> Stock synthétique
          </span>
        )}
      </div>
      {columns.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-slate-200">
          <table className="min-w-full text-left text-xs">
            <thead className="bg-slate-100 text-slate-600">
              <tr>
                {columns.map((c) => (
                  <th key={c} scope="col" className="px-3 py-1.5 font-semibold" title={c}>
                    {labels[c] ?? c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white font-mono text-slate-800">
              {shown.map((row, r) => (
                <tr key={r}>
                  {row.map((cell, c) => (
                    <td key={c} className={`whitespace-nowrap px-3 py-1 ${typeof cell === "number" ? "text-right" : ""}`}>
                      {fmtCell(cell)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length > shown.length && (
            <p className="bg-slate-50 px-3 py-1 text-[11px] text-slate-500">
              {shown.length} premières lignes affichées sur {rows.length}.
            </p>
          )}
        </div>
      )}
    </div>
  );
});
