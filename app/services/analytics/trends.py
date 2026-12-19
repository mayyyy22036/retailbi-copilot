"""Produits, couleurs, catégories... en hausse ou en baisse (US-17).

Le calcul est fait EN SQL avec des fonctions de fenêtre (SUM() OVER, RANK() OVER, LAG() OVER) :
  - ventes de la période récente et de la période précédente, de même granularité (jour, semaine, mois...) ;
  - croissance = évolution des ventes MOYENNES PAR JOUR (juste même si les deux périodes n'ont pas la même durée) ;
  - part de chaque élément dans les ventes de la période (SUM() OVER ()) pour savoir s'il gagne du terrain ;
  - seuil de volume minimal sur la période précédente : sans lui, passer de 1 à 4 ventes ferait « +300 % ».
Le classement est vérifiable : scripts/check_trends.py le compare à une requête de référence écrite à la main.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from app.services.analytics.common import Axis, Window, fr_number, fr_pct

Direction = Literal["hausse", "baisse"]


def build_trend_sql(
    axis: Axis, prev: Window, cur: Window, direction: Direction = "hausse", min_units: int = 10, top_n: int = 10
) -> str:
    """Requête de classement. Toutes les valeurs injectées sont des entiers ou viennent de la liste blanche AXES."""
    min_units, top_n = max(int(min_units), 1), min(max(int(top_n), 1), 100)
    join_channel = "\n  JOIN dim_channel c ON c.channel_id = s.channel_id" if axis.key == "canal" else ""
    order = "DESC" if direction == "hausse" else "ASC"
    sign = ">" if direction == "hausse" else "<"
    return f"""-- {axis.plural.capitalize()} en {direction} : {prev.label} -> {cur.label}
WITH ventes AS (
  SELECT {axis.expr} AS libelle,
         SUM(CASE WHEN s.date_key BETWEEN {prev.start_key} AND {prev.end_key} THEN s.quantity ELSE 0 END) AS unites_avant,
         SUM(CASE WHEN s.date_key BETWEEN {cur.start_key} AND {cur.end_key} THEN s.quantity ELSE 0 END) AS unites_apres,
         SUM(CASE WHEN s.date_key BETWEEN {cur.start_key} AND {cur.end_key} THEN s.price * s.quantity ELSE 0 END) AS ca_apres
  FROM fact_sales s
  JOIN dim_article a ON a.article_id = s.article_id{join_channel}
  WHERE s.date_key BETWEEN {prev.start_key} AND {cur.end_key}
  GROUP BY 1
), mesures AS (
  SELECT libelle, unites_avant, unites_apres, ca_apres,
         ROUND(100.0 * (unites_apres / {cur.days}.0 - unites_avant / {prev.days}.0)
               / NULLIF(unites_avant / {prev.days}.0, 0), 1) AS croissance_pct,
         ROUND(100.0 * unites_apres / NULLIF(SUM(unites_apres) OVER (), 0), 2) AS part_apres_pct,
         ROUND(100.0 * unites_avant / NULLIF(SUM(unites_avant) OVER (), 0), 2) AS part_avant_pct,
         SUM(unites_avant) OVER () AS total_avant,
         SUM(unites_apres) OVER () AS total_apres
  FROM ventes
)
SELECT RANK() OVER (ORDER BY croissance_pct {order}, unites_apres DESC) AS rang,
       libelle, unites_avant, unites_apres, croissance_pct,
       part_avant_pct, part_apres_pct, ROUND(ca_apres, 2) AS ca_apres, total_avant, total_apres
FROM mesures
WHERE unites_avant >= {min_units} AND croissance_pct {sign} 0
ORDER BY rang, libelle
LIMIT {top_n}"""


def build_series_sql(axis: Axis, labels_sql: str, start_key: int, end_key: int) -> str:
    """Série hebdomadaire des éléments choisis, avec l'évolution d'une semaine sur l'autre (LAG)."""
    join_channel = "\n  JOIN dim_channel c ON c.channel_id = s.channel_id" if axis.key == "canal" else ""
    return f"""WITH hebdo AS (
  SELECT {axis.expr} AS libelle, d.week_start_date AS semaine, SUM(s.quantity) AS unites
  FROM fact_sales s
  JOIN dim_article a ON a.article_id = s.article_id
  JOIN dim_date d ON d.date_key = s.date_key{join_channel}
  WHERE s.date_key BETWEEN {int(start_key)} AND {int(end_key)} AND {axis.expr} IN ({labels_sql})
  GROUP BY 1, 2
)
SELECT libelle, semaine, unites,
       ROUND(100.0 * (unites - LAG(unites) OVER w) / NULLIF(LAG(unites) OVER w, 0), 1) AS evolution_pct
FROM hebdo
WINDOW w AS (PARTITION BY libelle ORDER BY semaine)
ORDER BY libelle, semaine"""


@dataclass
class TrendRow:
    rank: int
    label: str
    units_before: int
    units_after: int
    growth_pct: float | None
    share_before_pct: float | None
    share_after_pct: float | None
    revenue_after: float | None


@dataclass
class TrendResult:
    axis: str
    direction: Direction
    granularity: str
    previous: dict[str, str]
    recent: dict[str, str]
    min_units: int
    total_before: int
    total_after: int
    market_growth_pct: float | None
    rows: list[TrendRow]
    sql: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _f(value: Any) -> float | None:
    return None if value is None else float(value)


def parse_trend_rows(columns: list[str], rows: list[list[Any]]) -> tuple[list[TrendRow], int, int]:
    idx = {c: i for i, c in enumerate(columns)}
    parsed = [
        TrendRow(
            rank=int(r[idx["rang"]]),
            label=str(r[idx["libelle"]]),
            units_before=int(r[idx["unites_avant"]]),
            units_after=int(r[idx["unites_apres"]]),
            growth_pct=_f(r[idx["croissance_pct"]]),
            share_before_pct=_f(r[idx["part_avant_pct"]]),
            share_after_pct=_f(r[idx["part_apres_pct"]]),
            revenue_after=_f(r[idx["ca_apres"]]),
        )
        for r in rows
    ]
    total_before = int(rows[0][idx["total_avant"]]) if rows else 0
    total_after = int(rows[0][idx["total_apres"]]) if rows else 0
    return parsed, total_before, total_after


def market_growth(total_before: int, total_after: int, prev: Window, cur: Window) -> float | None:
    if not total_before:
        return None
    before, after = total_before / prev.days, total_after / cur.days
    return round(100.0 * (after - before) / before, 1)


_DEFINITE = {
    "article": "l'article",
    "rayon": "le rayon",
    "univers": "l'univers",
    "motif": "le motif",
    "canal": "le canal",
}


def _the(axis: Axis) -> str:
    return _DEFINITE.get(axis.key, f"la {axis.singular}")


def describe_trends(result: TrendResult, axis: Axis, citation: int = 1, max_items: int = 5) -> str:
    """Réponse rédigée en français, sans nom de colonne, avec la citation [n] de la requête exécutée."""
    prev, cur = result.previous["label"], result.recent["label"]
    if not result.rows:
        return (
            f"Aucun élément ({axis.plural}) n'est en {result.direction} entre {prev} et {cur} "
            f"avec au moins {result.min_units} unités vendues sur la première période [{citation}]. "
            "Vous pouvez abaisser ce seuil ou choisir une période plus longue."
        )
    head = result.rows[0]
    verb = "progresse" if result.direction == "hausse" else "recule"
    lines = [
        f"**{head.label}** est {_the(axis)} qui {verb} le plus : "
        f"{fr_number(head.units_before)} → {fr_number(head.units_after)} unités vendues "
        f"({fr_pct(head.growth_pct)} en rythme journalier), entre {prev} et {cur} [{citation}].",
        "",
    ]
    for row in result.rows[1:max_items]:
        lines.append(
            f"- **{row.label}** : {fr_number(row.units_before)} → {fr_number(row.units_after)} unités "
            f"({fr_pct(row.growth_pct)})"
        )
    market = result.market_growth_pct
    lines += [
        "",
        "**Lecture** : "
        + (
            f"l'ensemble des ventes évolue de {fr_pct(market)} sur la même comparaison, "
            f"donc ces {axis.plural} {'gagnent' if result.direction == 'hausse' else 'perdent'} du terrain "
            f"(la part de **{head.label}** passe de {fr_number(head.share_before_pct or 0, 1)} % "
            f"à {fr_number(head.share_after_pct or 0, 1)} % des unités)."
            if market is not None
            else "pas de vente sur la période de référence."
        ),
        "",
        f"**Périmètre** : {axis.plural} ayant vendu au moins {fr_number(result.min_units)} unités sur la première "
        "période (en dessous, un pourcentage n'a pas de sens) ; échantillon de 5 % des clients H&M.",
    ]
    return "\n".join(lines)
