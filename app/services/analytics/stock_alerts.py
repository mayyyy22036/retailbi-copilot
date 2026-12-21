"""Alertes de rupture proche (US-16).

Règle (identique au corpus « regles_alertes_prevision.md », pour que le copilote cite la même définition) :
    stock estimé aujourd'hui = dernier relevé de stock - unités vendues depuis ce relevé (jamais négatif)
    ventes prévues par jour  = moyenne des 7 prochains jours prévus (US-21, Holt-Winters)
    couverture (jours)       = stock estimé / ventes prévues par jour
    alerte si couverture < seuil (ALERT_COVERAGE_DAYS, 7 jours par défaut, configurable)
    niveaux : « rupture » (stock estimé nul), « critique » (< seuil / 2), « alerte » (< seuil)

Le stock est SYNTHÉTIQUE (H&M ne publie pas de stock) : chaque alerte le rappelle (is_synthetic).
Le système prévient, l'humain décide (aucune commande automatique : WON'T HAVE).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from app.services.analytics.common import date_key, from_key
from app.services.analytics.forecast import FloatArray, forecast_model

HISTORY_DAYS = 182
FORECAST_HORIZON = 7
DEFAULT_THRESHOLD_DAYS = 7.0
MIN_DAILY_FORECAST = 0.05  # en dessous, l'article ne se vend presque plus : pas d'alerte (couverture infinie)


def latest_stock_sql(ref_key: int, article_id: int | None = None) -> str:
    only = f" AND st.article_id = {int(article_id)}" if article_id is not None else ""
    return f"""-- Dernier relevé de stock (SYNTHÉTIQUE) et ventes depuis ce relevé, au {int(ref_key)}
WITH dernier AS (
  SELECT DISTINCT ON (st.article_id) st.article_id, st.date_key, st.stock_units, st.is_synthetic,
         st.generator_version
  FROM fact_stock st
  WHERE st.date_key <= {int(ref_key)}{only}
  ORDER BY st.article_id, st.date_key DESC
)
SELECT d.article_id, a.prod_name, a.product_type_name, a.colour_group_name,
       d.date_key AS date_releve, d.stock_units AS stock_releve,
       COALESCE(SUM(s.quantity), 0) AS vendu_depuis_releve,
       d.is_synthetic, d.generator_version
FROM dernier d
JOIN dim_article a ON a.article_id = d.article_id
LEFT JOIN fact_sales s ON s.article_id = d.article_id AND s.date_key BETWEEN d.date_key AND {int(ref_key)}
GROUP BY d.article_id, a.prod_name, a.product_type_name, a.colour_group_name, d.date_key, d.stock_units,
         d.is_synthetic, d.generator_version
ORDER BY d.article_id"""


def daily_sales_sql(start_key: int, end_key: int, article_id: int | None = None) -> str:
    scope = (
        f"s.article_id = {int(article_id)}"
        if article_id is not None
        else "s.article_id IN (SELECT DISTINCT article_id FROM fact_stock)"
    )
    return f"""-- Ventes quotidiennes (unités) des articles suivis en stock
SELECT s.article_id, s.date_key, SUM(s.quantity) AS unites
FROM fact_sales s
WHERE s.date_key BETWEEN {int(start_key)} AND {int(end_key)} AND {scope}
GROUP BY s.article_id, s.date_key
ORDER BY s.article_id, s.date_key"""


def dense_matrix(rows: list[list[Any]], ids: list[int], start: dt.date, end: dt.date) -> FloatArray:
    """(article_id, date_key, unités) -> matrice (articles x jours), 0 les jours sans vente."""
    n_days = (end - start).days + 1
    pos = {aid: i for i, aid in enumerate(ids)}
    mat = np.zeros((len(ids), n_days))
    for article_id, key, units in rows:
        i = pos.get(int(article_id))
        if i is None:
            continue
        j = (from_key(key) - start).days
        if 0 <= j < n_days:
            mat[i, j] += float(units)
    return mat


@dataclass
class StockAlert:
    article_id: int
    name: str
    category: str
    colour: str
    level: str  # rupture | critique | alerte
    snapshot_date: str
    stock_snapshot: int
    sold_since_snapshot: int
    stock_estimated: int
    forecast_daily: float
    coverage_days: float
    threshold_days: float
    stockout_date: str
    units_last_7d: int
    units_prev_7d: int
    synthetic: bool
    generator_version: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def alert_level(stock: float, coverage: float, threshold: float) -> str | None:
    if stock <= 0:
        return "rupture"
    if coverage < threshold / 2:
        return "critique"
    if coverage < threshold:
        return "alerte"
    return None


LEVEL_ORDER = {"rupture": 0, "critique": 1, "alerte": 2}


def compute_alerts(
    stock_columns: list[str],
    stock_rows: list[list[Any]],
    sales: FloatArray,
    ids: list[int],
    ref: dt.date,
    threshold_days: float = DEFAULT_THRESHOLD_DAYS,
    horizon: int = FORECAST_HORIZON,
) -> tuple[list[StockAlert], dict[int, float]]:
    """Calcule toutes les alertes. Renvoie aussi la prévision journalière de chaque article (pour l'explication)."""
    idx = {c: i for i, c in enumerate(stock_columns)}
    daily = forecast_model(sales, horizon).daily_mean() if len(ids) else np.zeros(0)
    forecast_by_id = {aid: float(daily[i]) for i, aid in enumerate(ids)}
    row_of = {aid: i for i, aid in enumerate(ids)}
    alerts: list[StockAlert] = []
    for r in stock_rows:
        aid = int(r[idx["article_id"]])
        snapshot, sold = int(r[idx["stock_releve"]]), int(r[idx["vendu_depuis_releve"]])
        stock = max(snapshot - sold, 0)
        fc = forecast_by_id.get(aid, 0.0)
        if fc < MIN_DAILY_FORECAST and stock > 0:
            continue
        coverage = stock / max(fc, MIN_DAILY_FORECAST)
        level = alert_level(stock, coverage, threshold_days)
        if level is None:
            continue
        i = row_of.get(aid)
        last7 = int(sales[i, -7:].sum()) if i is not None else 0
        prev7 = int(sales[i, -14:-7].sum()) if i is not None else 0
        stockout = ref + dt.timedelta(days=int(np.floor(coverage)))
        alerts.append(
            StockAlert(
                article_id=aid,
                name=str(r[idx["prod_name"]] or f"Article {aid}"),
                category=str(r[idx["product_type_name"]] or ""),
                colour=str(r[idx["colour_group_name"]] or ""),
                level=level,
                snapshot_date=from_key(r[idx["date_releve"]]).isoformat(),
                stock_snapshot=snapshot,
                sold_since_snapshot=sold,
                stock_estimated=stock,
                forecast_daily=round(fc, 2),
                coverage_days=round(coverage, 1),
                threshold_days=threshold_days,
                stockout_date=stockout.isoformat(),
                units_last_7d=last7,
                units_prev_7d=prev7,
                synthetic=bool(r[idx["is_synthetic"]]),
                generator_version=str(r[idx["generator_version"]]),
            )
        )
    alerts.sort(key=lambda a: (LEVEL_ORDER[a.level], a.coverage_days, -a.forecast_daily))
    return alerts, forecast_by_id


def history_bounds(ref: dt.date, days: int = HISTORY_DAYS) -> tuple[dt.date, int, int]:
    start = ref - dt.timedelta(days=days - 1)
    return start, date_key(start), date_key(ref)
