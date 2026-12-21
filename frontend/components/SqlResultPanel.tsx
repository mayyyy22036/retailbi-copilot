"use client";

import { memo, useState } from "react";
import { AlertTriangle, Check, Copy, Table2 } from "lucide-react";

import { fmtCell } from "@/lib/format";
import type { JsonValue } from "@/lib/types";

const SQL_KEYWORDS =
  /\b(SELECT|FROM|WHERE|JOIN|LEFT|RIGHT|INNER|OUTER|ON|AND|OR|NOT|GROUP BY|ORDER BY|LIMIT|AS|WITH|DESC|ASC|HAVING|DISTINCT|CASE|WHEN|THEN|ELSE|END|IN|IS|NULL|BETWEEN|OVER|PARTITION BY|UNION|ALL|USING)\b/g;
const SQL_FUNCS = /\b(SUM|COUNT|AVG|MIN|MAX|ROUND|COALESCE|NULLIF|DATE_TRUNC|EXTRACT|LAG|LEAD|ROW_NUMBER|RANK|NTILE|CAST)\b(?=\s*\()/gi;

/** Coloration minimale : mots-clés, fonctions, chaînes et nombres. Le texte reste échappé par React. */
function highlight(sql: string) {
  const parts: { text: string; cls?: string }[] = [];
  const re = new RegExp(`('(?:[^']|'')*')|(${SQL_FUNCS.source})|(${SQL_KEYWORDS.source})|(\\b\\d+(?:\\.\\d+)?\\b)|(--[^\\n]*)`, "gi");
  let last = 0;
  for (const m of sql.matchAll(re)) {
    const start = m.index ?? 0;
    if (start > last) parts.push({ text: sql.slice(last, start) });
    const cls = m[1] ? "text-warn-fg" : m[2] ? "text-cyan-fg" : m[4] ? "text-[#9EC2FF]" : m[6] ? "text-warn-fg" : "text-mute";
    parts.push({ text: m[0], cls });
    last = start + m[0].length;
  }
  if (last < sql.length) parts.push({ text: sql.slice(last) });
  return parts;
}

export function SqlCode({ sql, fileName = "requete.sql" }: { sql: string; fileName?: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(sql);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="overflow-hidden rounded-lg border border-line bg-code">
      <div className="flex items-center justify-between border-b border-line-soft py-1.5 pl-3 pr-2 text-[11.5px] text-mute">
        <span className="font-mono">{fileName}</span>
        <button type="button" onClick={() => void copy()} className="btn h-6 px-2 text-[11.5px]">
          {copied ? <Check className="h-3 w-3" aria-hidden /> : <Copy className="h-3 w-3" aria-hidden />}
          {copied ? "Copié" : "Copier"}
        </button>
      </div>
      <pre className="overflow-x-auto px-3.5 py-3 font-mono text-[12.5px] leading-[1.7] text-fg-2">
        <code>
          {highlight(sql).map((p, i) =>
            p.cls ? (
              <span key={i} className={p.cls}>
                {p.text}
              </span>
            ) : (
              <span key={i}>{p.text}</span>
            ),
          )}
        </code>
      </pre>
    </div>
  );
}

/** Identifiants, clés et années : affichés tels quels (pas « 20 200 901 »). */
const RAW_NUMBER = /(^id$|_id$|_key$|^year$|^annee$|^iso_year$|^date_key$)/i;

interface ResultTableProps {
  columns: string[];
  rows: JsonValue[][];
  labels?: Record<string, string>;
  maxRows?: number;
  /** Afficher les noms SQL en infobulle (vue technique). */
  className?: string;
}

/** Tableau du résultat : en-têtes en langage métier (labels), nombres alignés à droite. */
export const ResultTable = memo(function ResultTable({ columns, rows, labels = {}, maxRows = 10, className }: ResultTableProps) {
  const [all, setAll] = useState(false);
  const shown = all ? rows : rows.slice(0, maxRows);
  const numeric = columns.map((_, c) => rows.every((r) => r[c] === null || typeof r[c] === "number"));
  return (
    <div className={className}>
      <div className="overflow-x-auto">
        <table className="data-table min-w-full">
          <thead>
            <tr>
              {columns.map((c, i) => (
                <th key={c} scope="col" title={c} className={numeric[i] ? "text-right" : undefined}>
                  {labels[c] ?? c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((row, r) => (
              <tr key={r}>
                {row.map((cell, c) => (
                  <td key={c} className={numeric[c] ? "num whitespace-nowrap text-right text-fg" : "whitespace-nowrap text-fg-2"}>
                    {typeof cell === "number" && RAW_NUMBER.test(columns[c] ?? "") ? String(cell) : fmtCell(cell)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > maxRows && (
        <div className="flex items-center justify-between border-t border-line-soft px-3.5 py-2 text-xs text-mute">
          <span>
            {shown.length.toLocaleString("fr-FR")} ligne(s) affichée(s) sur {rows.length.toLocaleString("fr-FR")}
          </span>
          <button type="button" className="font-medium text-brand-fg hover:text-[#A9C6FF]" onClick={() => setAll((v) => !v)}>
            {all ? "Réduire" : "Tout afficher"}
          </button>
        </div>
      )}
    </div>
  );
});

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

/** Requête validée + résultat : la preuve d'une réponse chiffrée (volet des sources). */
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
  return (
    <div className="space-y-2.5">
      <SqlCode sql={sql} />
      <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-mute">
        <Table2 className="h-3.5 w-3.5" aria-hidden />
        <span>
          Tables : <span className="font-mono text-fg-2">{tables.join(", ") || "?"}</span>
        </span>
        <span>· {rowCount.toLocaleString("fr-FR")} ligne(s)</span>
        {truncated && (
          <span className="chip bg-warn-bg text-warn-fg">
            <AlertTriangle className="h-3 w-3" aria-hidden /> Résultat tronqué (limite de lignes atteinte)
          </span>
        )}
        {synthetic && (
          <span className="chip bg-warn-bg text-warn-fg">
            <AlertTriangle className="h-3 w-3" aria-hidden /> Stock synthétique
          </span>
        )}
      </div>
      {columns.length > 0 && (
        <div className="overflow-hidden rounded-lg border border-line">
          <ResultTable columns={columns} rows={rows} labels={labels} maxRows={maxRows} />
        </div>
      )}
    </div>
  );
});
