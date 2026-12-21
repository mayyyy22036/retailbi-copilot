"use client";

/**
 * Data Explorer : schéma en étoile (GET /api/v1/catalog), volume et aperçu de chaque table, console SQL
 * en lecture seule (POST /sql, même garde-fou que le Copilote). Seul écran où les noms techniques apparaissent.
 */

import { useMemo, useState, type FormEvent } from "react";
import { Database, KeyRound, Play, Search, Table2 } from "lucide-react";

import { ResultTable } from "@/components/SqlResultPanel";
import { Page } from "@/components/ui/Page";
import { Chip, EmptyState, ErrorState, LoadingBlock, PageHeader, Panel, PanelHeader } from "@/components/ui/primitives";
import { useAsync } from "@/hooks/useAsync";
import { getCatalog, runSql, type SqlRows } from "@/lib/api";
import { cn } from "@/lib/cn";
import { fmtInt } from "@/lib/format";

import { toNum } from "../dashboard/queries";

const ROLE: Record<string, { label: string; tone: "brand" | "cyan" | "warn" }> = {
  fact_sales: { label: "faits", tone: "brand" },
  fact_stock: { label: "faits · simulé", tone: "warn" },
};

const DESCRIPTION: Record<string, string> = {
  fact_sales: "Une ligne par article vendu (échantillon de 5 % des clients).",
  fact_stock: "Stock hebdomadaire SIMULÉ des 500 articles les plus vendus.",
  dim_date: "Calendrier : jour, semaine ISO, mois, saison.",
  dim_article: "Produits : type, groupe, couleur, univers, section.",
  dim_customer: "Clients pseudonymisés : tranche d'âge, statut club.",
  dim_channel: "Canaux 1 et 2 (signification non documentée).",
};

const EXAMPLE = `SELECT d.year AS annee, count(*) AS articles_vendus
FROM fact_sales f JOIN dim_date d ON d.date_key = f.date_key
GROUP BY d.year ORDER BY d.year`;

export function DataExplorerScreen() {
  const catalog = useAsync((s) => getCatalog(s), []);
  const [selected, setSelected] = useState("fact_sales");
  const [filter, setFilter] = useState("");
  const count = useAsync((s) => runSql(`SELECT count(*) AS n FROM ${selected}`, s), [selected]);
  const preview = useAsync((s) => runSql(`SELECT * FROM ${selected} LIMIT 20`, s), [selected]);
  const [sql, setSql] = useState(EXAMPLE);
  const [result, setResult] = useState<SqlRows | null>(null);
  const [sqlError, setSqlError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);

  const table = catalog.data?.tables.find((t) => t.name === selected);
  const columns = useMemo(
    () => (table?.columns ?? []).filter((c) => `${c.name} ${c.description}`.toLowerCase().includes(filter.trim().toLowerCase())),
    [table, filter],
  );

  const run = async (e: FormEvent) => {
    e.preventDefault();
    setRunning(true);
    setSqlError(null);
    try {
      setResult(await runSql(sql));
    } catch (err) {
      setResult(null);
      setSqlError(err instanceof Error ? err.message : "Échec de la requête");
    } finally {
      setRunning(false);
    }
  };

  return (
    <Page wide>
      <PageHeader
        eyebrow="Données"
        title="Data Explorer"
        description="Schéma en étoile « retail » sur PostgreSQL. Toutes les requêtes passent par le garde-fou : lecture seule, tables autorisées, 200 lignes au plus."
      />

      {catalog.error && (
        <Panel>
          <ErrorState message={`Catalogue indisponible (${catalog.error}).`} hint="La route GET /api/v1/catalog est-elle présente dans l'API ?" onRetry={catalog.reload} />
        </Panel>
      )}

      <div className="grid gap-4 xl:grid-cols-[260px_minmax(0,1fr)]">
        <Panel>
          <PanelHeader title="Tables" subtitle={catalog.data ? `schéma ${catalog.data.schema}` : undefined} icon={<Database className="h-4 w-4 text-mute" aria-hidden />} />
          {catalog.loading && !catalog.data && <LoadingBlock lines={6} />}
          <ul className="flex flex-col p-1.5">
            {catalog.data?.tables.map((t) => (
              <li key={t.name}>
                <button
                  type="button"
                  onClick={() => setSelected(t.name)}
                  aria-pressed={selected === t.name}
                  className={cn("flex w-full flex-col gap-1 rounded-ctl px-3 py-2 text-left transition-colors hover:bg-hover", selected === t.name && "bg-active")}
                >
                  <span className="flex items-center gap-2">
                    <Table2 className="h-3.5 w-3.5 text-mute" aria-hidden />
                    <span className="font-mono text-[12.5px] text-fg">{t.name}</span>
                    {ROLE[t.name] ? <Chip tone={ROLE[t.name]?.tone}>{ROLE[t.name]?.label}</Chip> : <Chip>dimension</Chip>}
                  </span>
                  <span className="text-[11.5px] leading-snug text-mute">{DESCRIPTION[t.name] ?? `${t.columns.length} colonnes`}</span>
                </button>
              </li>
            ))}
          </ul>
          {catalog.data && catalog.data.rules.length > 0 && (
            <div className="border-t border-line-soft px-[18px] py-3.5">
              <p className="eyebrow mb-2">Règles métier</p>
              <ul className="flex list-disc flex-col gap-1.5 pl-4 text-[11.5px] leading-snug text-fg-3">
                {catalog.data.rules.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            </div>
          )}
        </Panel>

        <div className="flex min-w-0 flex-col gap-4">
          <Panel>
            <PanelHeader
              title={<span className="font-mono">{selected}</span>}
              subtitle={
                count.data ? `${fmtInt(toNum(count.data.rows[0]?.[0]))} lignes · ${table?.columns.length ?? 0} colonnes` : count.error ? "volume indisponible" : "comptage…"
              }
              actions={
                <label className="flex h-7 items-center gap-2 rounded-ctl border border-[#1E2A40] bg-sunk px-2 text-mute focus-within:border-brand-ring">
                  <Search className="h-3.5 w-3.5" aria-hidden />
                  <input
                    value={filter}
                    onChange={(e) => setFilter(e.target.value)}
                    placeholder="Filtrer les colonnes"
                    aria-label="Filtrer les colonnes"
                    className="w-36 bg-transparent text-xs text-fg outline-none placeholder:text-mute"
                  />
                </label>
              }
            />
            <div className="overflow-x-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Colonne</th>
                    <th scope="col">Type</th>
                    <th scope="col">Description</th>
                  </tr>
                </thead>
                <tbody>
                  {columns.map((c) => (
                    <tr key={c.name}>
                      <td className="whitespace-nowrap font-mono text-fg">
                        {(c.name.endsWith("_key") || c.name.endsWith("_id")) && <KeyRound className="mr-1.5 inline h-3 w-3 text-warn-fg" aria-label="clé" />}
                        {c.name}
                      </td>
                      <td className="whitespace-nowrap font-mono text-xs text-cyan-fg">{c.type}</td>
                      <td className="font-normal text-fg-3">{c.description}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>

          <Panel>
            <PanelHeader title="Aperçu" subtitle="20 premières lignes" />
            {preview.loading && !preview.data && <LoadingBlock lines={5} />}
            {preview.error && <ErrorState message={preview.error} onRetry={preview.reload} />}
            {preview.data && <ResultTable columns={preview.data.columns} rows={preview.data.rows} maxRows={20} />}
          </Panel>

          <Panel>
            <PanelHeader title="Console SQL (lecture seule)" subtitle="SELECT uniquement ; LIMIT ajouté ou ramené à 200 lignes" />
            <form onSubmit={run} className="flex flex-col gap-3 p-[18px]">
              <label htmlFor="sql-console" className="sr-only">
                Requête SQL
              </label>
              <textarea
                id="sql-console"
                value={sql}
                onChange={(e) => setSql(e.target.value)}
                spellCheck={false}
                rows={5}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                    e.preventDefault();
                    e.currentTarget.form?.requestSubmit();
                  }
                }}
                className="resize-y rounded-ctl border border-line-strong bg-code p-3 font-mono text-[12.5px] leading-relaxed text-fg outline-none focus:border-brand-ring"
              />
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11.5px] text-mute">Ctrl+Entrée pour exécuter</span>
                <button type="submit" className="btn btn-primary" disabled={running || sql.trim().length < 8}>
                  <Play className="h-3.5 w-3.5" aria-hidden /> {running ? "Exécution…" : "Exécuter"}
                </button>
              </div>
            </form>
            {sqlError && <ErrorState message={sqlError} />}
            {result &&
              (result.rows.length === 0 ? (
                <EmptyState icon={<Table2 className="h-5 w-5" />} title="Aucune ligne" />
              ) : (
                <>
                  <ResultTable columns={result.columns} rows={result.rows} maxRows={25} className="border-t border-line-soft" />
                  <p className="border-t border-line-soft px-[18px] py-2 text-[11.5px] text-mute">{fmtInt(result.rowCount)} ligne(s)</p>
                </>
              ))}
          </Panel>
        </div>
      </div>
    </Page>
  );
}
