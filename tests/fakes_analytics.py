"""Doublures des analyses avancées : un exécuteur SQL simulé qui répond selon le type de requête (aucune base)."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LAST = dt.date(2020, 9, 22)
ARTICLES = {
    706016001: ("Jade HW Skinny", "Trousers", "Black", 30, 0.25),  # stock bas, ventes fortes -> alerte
    372860001: ("7p Basic Shaftless", "Socks", "Black", 0, 0.1),  # stock nul -> rupture
    610776002: ("Tilly (1)", "T-shirt", "White", 400, 0.1),  # stock confortable -> pas d'alerte
}
DAILY_RATE = {706016001: 6.0, 372860001: 2.0, 610776002: 4.0}


def key(day: dt.date) -> int:
    return day.year * 10_000 + day.month * 100 + day.day


def daily_rows(article_id: int | None = None, days: int = 182) -> list[list[Any]]:
    rng = np.random.default_rng(3)
    rows = []
    for aid, rate in DAILY_RATE.items():
        if article_id is not None and aid != article_id:
            continue
        for i in range(days):
            day = LAST - dt.timedelta(days=days - 1 - i)
            weekly = 1.3 if day.weekday() >= 5 else 0.9
            units = int(rng.poisson(rate * weekly))
            if units:
                rows.append([aid, key(day), units])
    return rows


STOCK_COLUMNS = [
    "article_id",
    "prod_name",
    "product_type_name",
    "colour_group_name",
    "date_releve",
    "stock_releve",
    "vendu_depuis_releve",
    "is_synthetic",
    "generator_version",
]
TREND_COLUMNS = [
    "rang",
    "libelle",
    "unites_avant",
    "unites_apres",
    "croissance_pct",
    "part_avant_pct",
    "part_apres_pct",
    "ca_apres",
    "total_avant",
    "total_apres",
]


class FakeAnalyticsExecutor:
    """Répond à chaque requête des analyses avancées avec des données fixes ; garde la trace des SQL reçus."""

    def __init__(self) -> None:
        self.queries: list[str] = []

    async def run(self, sql: str) -> tuple[list[str], list[list[Any]]]:
        self.queries.append(sql)
        if sql.startswith("SELECT max(date_key)"):
            return ["max"], [[key(LAST)]]
        if sql.startswith("-- Dernier relevé"):
            only = [aid for aid in ARTICLES if f"st.article_id = {aid}" in sql]
            rows = []
            for aid, (name, cat, colour, stock, _) in ARTICLES.items():
                if only and aid not in only:
                    continue
                sold = 2 if stock else 0
                rows.append([aid, name, cat, colour, 20200921, stock + sold, sold, True, "stock-v2"])
            return STOCK_COLUMNS, rows
        if sql.startswith("-- Ventes quotidiennes (unités)"):
            match = [aid for aid in ARTICLES if f"s.article_id = {aid}" in sql]
            return ["article_id", "date_key", "unites"], daily_rows(match[0] if match else None)
        if sql.startswith("-- Ventes quotidiennes :"):
            totals: dict[int, int] = {}
            for _, k, u in daily_rows():
                totals[k] = totals.get(k, 0) + u
            return ["date_key", "unites"], [[k, u] for k, u in sorted(totals.items())]
        if "WITH ventes AS" in sql:
            rows = [
                [1, "Light Pink", 200, 320, 60.0, 10.0, 14.0, 9.5, 2000, 2280],
                [2, "White", 400, 480, 20.0, 20.0, 21.1, 12.1, 2000, 2280],
            ]
            return TREND_COLUMNS, rows
        if sql.startswith("SELECT DISTINCT"):
            if "product_type_name" in sql:
                return ["v"], [["Trousers"], ["Socks"], ["T-shirt"]]
            return ["v"], [["Black"], ["White"], ["Light Pink"]]
        raise AssertionError(f"requête inattendue : {sql[:80]}")
