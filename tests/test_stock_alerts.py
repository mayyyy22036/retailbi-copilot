"""Alertes de rupture (US-16) et stock synthétique reproductible (generate_stock.py)."""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fakes_analytics import ARTICLES, LAST, STOCK_COLUMNS, daily_rows

from app.services.analytics.stock_alerts import (
    alert_level,
    compute_alerts,
    daily_sales_sql,
    dense_matrix,
    latest_stock_sql,
)

spec = importlib.util.spec_from_file_location("generate_stock", ROOT / "scripts" / "generate_stock.py")
assert spec and spec.loader
generate_stock = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generate_stock)


def stock_rows() -> list[list[object]]:
    return [
        [aid, name, cat, col, 20200921, stock + 2, 2, True, "stock-v2"]
        for aid, (name, cat, col, stock, _) in ARTICLES.items()
    ]


def matrix() -> tuple[np.ndarray, list[int]]:
    ids = list(ARTICLES)
    start = LAST - dt.timedelta(days=181)
    return dense_matrix(daily_rows(), ids, start, LAST), ids


@pytest.mark.parametrize(
    ("stock", "coverage", "expected"),
    [(0, 0.0, "rupture"), (5, 2.0, "critique"), (5, 5.0, "alerte"), (50, 7.0, None), (50, 30.0, None)],
)
def test_alert_levels(stock: int, coverage: float, expected: str | None) -> None:
    assert alert_level(stock, coverage, 7.0) == expected


def test_compute_alerts_rules() -> None:
    sales, ids = matrix()
    alerts, forecast = compute_alerts(STOCK_COLUMNS, stock_rows(), sales, ids, LAST, threshold_days=7)
    by_id = {a.article_id: a for a in alerts}
    assert set(by_id) == {706016001, 372860001}  # le T-shirt a 400 unités : pas d'alerte
    assert alerts[0].level == "rupture" and alerts[0].article_id == 372860001  # le plus urgent d'abord
    jade = by_id[706016001]
    assert jade.stock_estimated == 30 and jade.sold_since_snapshot == 2
    assert jade.coverage_days == pytest.approx(30 / jade.forecast_daily, abs=0.06)
    assert jade.level == "alerte" and jade.synthetic
    assert dt.date.fromisoformat(jade.stockout_date) == LAST + dt.timedelta(days=int(jade.coverage_days))
    assert 4 < forecast[706016001] < 8


def test_threshold_is_configurable() -> None:
    sales, ids = matrix()
    alerts, _ = compute_alerts(STOCK_COLUMNS, stock_rows(), sales, ids, LAST, threshold_days=200)
    assert len(alerts) == 3
    alerts, _ = compute_alerts(STOCK_COLUMNS, stock_rows(), sales, ids, LAST, threshold_days=1)
    assert [a.level for a in alerts] == ["rupture"]


def test_stock_never_negative_and_dead_articles_ignored() -> None:
    rows = [[1, "A", "", "", 20200921, 3, 10, True, "v"], [2, "B", "", "", 20200921, 5, 0, True, "v"]]
    sales = np.zeros((2, 60))
    sales[0, :] = 2.0
    alerts, _ = compute_alerts(STOCK_COLUMNS, rows, sales, [1, 2], LAST)
    assert [(a.article_id, a.stock_estimated, a.level) for a in alerts] == [(1, 0, "rupture")]


def test_sql_builders_cast_ids() -> None:
    assert "st.article_id = 42" in latest_stock_sql(20200922, 42)
    assert "DISTINCT ON (st.article_id)" in latest_stock_sql(20200922)
    with pytest.raises(ValueError):
        daily_sales_sql(1, 2, "1 OR 1=1")  # type: ignore[arg-type]


def test_dense_matrix_fills_missing_days_with_zero() -> None:
    mat = dense_matrix([[7, 20200921, 3], [7, 20200922, 1], [8, 20200101, 9]], [7], dt.date(2020, 9, 20), LAST)
    np.testing.assert_array_equal(mat, [[0, 3, 1]])


# --------------------------------------------------------------------------- #
# generate_stock.py
# --------------------------------------------------------------------------- #
def weekly(n_articles: int = 20, n_weeks: int = 30) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    mondays = pd.date_range("2020-02-24", periods=n_weeks, freq="7D").strftime("%Y%m%d").astype(int)
    return pd.DataFrame(
        [(w, 100_000 + a, int(rng.poisson(20))) for a in range(n_articles) for w in mondays],
        columns=["week_key", "article_id", "units"],
    )


def test_same_seed_same_stock_and_flags() -> None:
    a, b = generate_stock.generate_stock(weekly(), 42), generate_stock.generate_stock(weekly(), 42)
    assert generate_stock.fingerprint(a) == generate_stock.fingerprint(b)
    assert a["is_synthetic"].all() and (a["generator_version"] == "stock-v2").all() and (a["seed"] == 42).all()
    assert (a["stock_units"] >= 0).all()
    assert generate_stock.fingerprint(generate_stock.generate_stock(weekly(), 7)) != generate_stock.fingerprint(a)


def test_adding_articles_does_not_change_existing_stock() -> None:
    small = generate_stock.generate_stock(weekly(5), 42)
    big = generate_stock.generate_stock(weekly(20), 42)
    merged = small.merge(big, on=["date_key", "article_id"], suffixes=("_s", "_b"))
    assert len(merged) == len(small)
    assert (merged["stock_units_s"] == merged["stock_units_b"]).all()


def test_shortage_rate_controls_near_stockouts() -> None:
    base = generate_stock.stock_summary(generate_stock.generate_stock(weekly(50, 50), 1, shortage_rate=0.0))
    many = generate_stock.stock_summary(generate_stock.generate_stock(weekly(50, 50), 1, shortage_rate=0.5))
    assert many["lignes_a_zero"] > base["lignes_a_zero"]
    assert many["lignes"] == base["lignes"] == 2500


def test_empty_input() -> None:
    out = generate_stock.generate_stock(weekly(0), 42)
    assert out.empty and generate_stock.stock_summary(out)["articles"] == 0


def test_cli_defaults() -> None:
    args = generate_stock.parse_args([])
    assert (args.seed, args.top_n, args.shortage_rate, args.dry_run) == (42, 500, 0.05, False)
