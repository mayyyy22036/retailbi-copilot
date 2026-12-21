/**
 * Requêtes de lecture des tableaux de bord. Elles passent par POST /sql, donc par le même garde-fou que le
 * Copilote (SELECT seul, tables autorisées, LIMIT) et le même rôle PostgreSQL en lecture seule.
 */

import type { JsonValue } from "@/lib/types";

const where = (channel: number, extra?: string) => {
  const parts = [channel > 0 ? `f.channel_id = ${channel}` : null, extra ?? null].filter(Boolean);
  return parts.length ? `WHERE ${parts.join(" AND ")}` : "";
};

export const Q = {
  categories: (channel: number) =>
    `SELECT a.product_type_name AS categorie, sum(f.price) AS ca, count(*) AS unites
FROM fact_sales f JOIN dim_article a ON a.article_id = f.article_id ${where(channel)}
GROUP BY a.product_type_name ORDER BY ca DESC LIMIT 10`,
  univers: (channel: number) =>
    `SELECT a.index_group_name AS univers, sum(f.price) AS ca
FROM fact_sales f JOIN dim_article a ON a.article_id = f.article_id ${where(channel)}
GROUP BY a.index_group_name ORDER BY ca DESC LIMIT 10`,
  ages: (channel: number) =>
    `SELECT c.age_band AS tranche, sum(f.price) AS ca, count(DISTINCT f.customer_key) AS clients
FROM fact_sales f JOIN dim_customer c ON c.customer_key = f.customer_key ${where(channel)}
GROUP BY c.age_band ORDER BY c.age_band LIMIT 10`,
  weekdays: (channel: number) =>
    `SELECT d.day_of_week AS jour, count(*) AS unites
FROM fact_sales f JOIN dim_date d ON d.date_key = f.date_key ${where(channel)}
GROUP BY d.day_of_week ORDER BY d.day_of_week LIMIT 7`,
};

/** Nombre JSON ou chaîne numérique (selon le pilote), sinon null. */
export function toNum(v: JsonValue | undefined): number | null {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v))) return Number(v);
  return null;
}

export const toStr = (v: JsonValue | undefined): string => (v === null || v === undefined ? "non renseigné" : String(v));

export const WEEKDAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"];

/** Libellés français des univers (index_group_name) ; une valeur inconnue reste telle quelle. */
export const UNIVERS_FR: Record<string, string> = {
  Ladieswear: "Femme",
  Menswear: "Homme",
  Divided: "Divided (jeune)",
  "Baby/Children": "Enfant",
  Sport: "Sport",
};

export const AGE_FR = (band: string) => (band === "inconnu" ? "âge inconnu" : band === "60+" ? "60 ans et +" : band === "<20" ? "moins de 20 ans" : `${band} ans`);
