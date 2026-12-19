"""Hausses (US-17) : périodes complètes, SQL à fenêtres, réponse en français sans nom de colonne."""

from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fakes_analytics import TREND_COLUMNS

from app.services.analytics.common import (
    AXES,
    compare_windows,
    detect_axis,
    detect_granularity,
    fr_pct,
    fr_units,
    sql_literal,
)
from app.services.analytics.trends import (
    TrendResult,
    build_series_sql,
    build_trend_sql,
    describe_trends,
    market_growth,
    parse_trend_rows,
)

LAST = dt.date(2020, 9, 22)  # un mardi


@pytest.mark.parametrize(
    ("granularity", "prev", "cur"),
    [
        ("jour", ("2020-09-21", "2020-09-21"), ("2020-09-22", "2020-09-22")),
        ("semaine", ("2020-09-07", "2020-09-13"), ("2020-09-14", "2020-09-20")),
        ("mois", ("2020-07-01", "2020-07-31"), ("2020-08-01", "2020-08-31")),
        ("trimestre", ("2020-01-01", "2020-03-31"), ("2020-04-01", "2020-06-30")),
        ("28j", ("2020-07-29", "2020-08-25"), ("2020-08-26", "2020-09-22")),
    ],
)
def test_compare_windows_are_complete_periods(granularity: str, prev: tuple[str, str], cur: tuple[str, str]) -> None:
    p, c = compare_windows(granularity, LAST)
    assert (p.start.isoformat(), p.end.isoformat()) == prev
    assert (c.start.isoformat(), c.end.isoformat()) == cur
    assert c.end <= LAST


def test_month_window_when_data_ends_on_month_end_and_in_january() -> None:
    _, cur = compare_windows("mois", dt.date(2020, 8, 31))
    assert cur.start == dt.date(2020, 8, 1)
    prev, cur = compare_windows("mois", dt.date(2020, 1, 15))
    assert (prev.start, cur.start) == (dt.date(2019, 11, 1), dt.date(2019, 12, 1))
    prev, cur = compare_windows("trimestre", dt.date(2020, 2, 10))
    assert (prev.start, cur.start, cur.end) == (dt.date(2019, 7, 1), dt.date(2019, 10, 1), dt.date(2019, 12, 31))
    with pytest.raises(ValueError):
        compare_windows("décennie", LAST)


def test_trend_sql_uses_window_functions_and_only_integers() -> None:
    prev, cur = compare_windows("mois", LAST)
    sql = build_trend_sql(AXES["couleur"], prev, cur, "hausse", min_units=5, top_n=10**6)
    for fragment in ("SUM(unites_apres) OVER ()", "RANK() OVER (ORDER BY croissance_pct DESC", "LIMIT 100"):
        assert fragment in sql
    assert "BETWEEN 20200701 AND 20200731" in sql and "/ 31.0" in sql


def test_min_units_must_be_an_integer() -> None:
    prev, cur = compare_windows("jour", LAST)
    with pytest.raises(ValueError):
        build_trend_sql(AXES["article"], prev, cur, min_units="1 OR 1=1")  # type: ignore[arg-type]


def test_decline_and_channel_axis() -> None:
    prev, cur = compare_windows("semaine", LAST)
    sql = build_trend_sql(AXES["canal"], prev, cur, "baisse")
    assert "JOIN dim_channel c" in sql and "croissance_pct ASC" in sql and "croissance_pct < 0" in sql


def test_series_sql_uses_lag() -> None:
    sql = build_series_sql(AXES["couleur"], sql_literal("Light Pink") + ", " + sql_literal("Kid's"), 20200101, 20200922)
    assert "LAG(unites) OVER w" in sql and "'Kid''s'" in sql


def test_unknown_axis_is_refused() -> None:
    with pytest.raises(KeyError):
        _ = AXES["prod_name; DELETE"]


def _result() -> TrendResult:
    prev, cur = compare_windows("mois", LAST)
    rows = [
        [1, "Light Pink", 200, 320, 60.0, 10.0, 14.0, 9.5, 2000, 2280],
        [2, "White", 400, 480, 20.0, 20.0, 21.1, 12.1, 2000, 2280],
    ]
    parsed, before, after = parse_trend_rows(TREND_COLUMNS, rows)
    return TrendResult(
        "couleur",
        "hausse",
        "mois",
        {"label": prev.label},
        {"label": cur.label},
        10,
        before,
        after,
        market_growth(before, after, prev, cur),
        parsed,
        "SELECT 1",
    )


def test_answer_is_natural_french_without_column_names() -> None:
    text = describe_trends(_result(), AXES["couleur"])
    assert text.startswith("**Light Pink** est la couleur qui progresse le plus")
    assert "juillet 2020" in text and "août 2020" in text and "[1]" in text
    assert "+60 %" in text and "+14 %" in text  # 2280 vs 2000 sur 31 jours chacun
    assert not re.search(r"\b\w+_\w+\b", text), "aucun nom de colonne technique dans la réponse"


def test_empty_answer_suggests_what_to_do() -> None:
    result = _result()
    result.rows = []
    assert "abaisser ce seuil" in describe_trends(result, AXES["article"])


def test_market_growth_per_day() -> None:
    prev, cur = compare_windows("mois", LAST)
    assert market_growth(0, 10, prev, cur) is None
    assert market_growth(3100, 3100, prev, cur) == 0.0


@pytest.mark.parametrize(
    ("question", "axis", "granularity"),
    [
        ("Quelles couleurs sont en hausse d'un mois à l'autre ?", "couleur", "mois"),
        ("Quels types de produit progressent cette semaine ?", "categorie", "semaine"),
        ("Quels articles montent d'un jour à l'autre ?", "article", "jour"),
        ("Tendance par rayon sur le trimestre", "rayon", "trimestre"),
        ("Qu'est-ce qui décolle ?", "article", "28j"),
    ],
)
def test_detection(question: str, axis: str, granularity: str) -> None:
    assert detect_axis(question).key == axis
    assert detect_granularity(question) == granularity


def test_french_numbers() -> None:
    assert fr_units(1) == "1 unité" and fr_units(0.8, 1) == "0,8 unité" and fr_units(1234) == "1\u202f234 unités"
    assert fr_pct(None) == "nouveau" and fr_pct(-3.26) == "−3,3 %" and fr_pct(12.0) == "+12 %"
