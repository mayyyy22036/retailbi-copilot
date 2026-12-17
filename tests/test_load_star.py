"""Tests hors ligne du chargement en étoile (aucune base, aucun réseau, aucun LLM)."""

import importlib.util
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("load_star", ROOT / "scripts" / "load_star.py")
load_star = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(load_star)


@pytest.mark.parametrize(
    "age, band",
    [
        (16, "<20"),
        (19, "<20"),
        (20, "20-29"),
        (29, "20-29"),
        (45.0, "40-49"),
        (59, "50-59"),
        (60, "60+"),
        (99, "60+"),
        (None, "inconnu"),
        (float("nan"), "inconnu"),
    ],
)
def test_age_band(age, band):
    assert load_star.age_band(age) == band


def test_date_keys():
    s = pd.Series(["2018-09-20", "2020-09-22"])
    assert load_star.date_keys(s).tolist() == [20180920, 20200922]


def _customers(n=100):
    return pd.DataFrame(
        {
            "customer_id": [f"hash{i:04d}" for i in range(n)],
            "FN": None,
            "Active": None,
            "club_member_status": ["ACTIVE", None] * (n // 2),
            "fashion_news_frequency": ["None", "NONE", "Regularly", None] * (n // 4),
            "age": [25.0, float("nan")] * (n // 2),
            "postal_code": ["secret"] * n,
        }
    )


def test_sample_is_reproducible_and_keys_are_unique():
    a = load_star.sample_customers(_customers(), 10, seed=42)
    b = load_star.sample_customers(_customers(), 10, seed=42)
    assert len(a) == 10
    assert a["customer_id"].tolist() == b["customer_id"].tolist()
    assert sorted(a["customer_key"]) == list(range(1, 11))


def test_sample_pct_must_be_valid():
    with pytest.raises(ValueError):
        load_star.sample_customers(_customers(), 0, seed=1)


def test_dim_customer_has_no_personal_data():
    sampled = load_star.sample_customers(_customers(), 100, seed=1)
    dim = load_star.transform_customers(sampled)
    assert list(dim.columns) == ["customer_key", "age_band", "club_member_status", "fashion_news_frequency"]
    assert "secret" not in dim.to_csv()
    assert not dim["customer_key"].astype(str).str.startswith("hash").any()
    assert set(dim["fashion_news_frequency"]) == {"NONE", "REGULARLY", "inconnu"}
    assert set(dim["club_member_status"]) == {"ACTIVE", "inconnu"}


def test_transactions_are_filtered_and_pseudonymised():
    chunk = pd.DataFrame(
        {
            "t_dat": ["2019-01-02", "2019-01-03", "2019-01-04"],
            "customer_id": ["keep", "drop", "keep"],
            "article_id": [108775015, 108775044, 108775051],
            "price": [0.0508474576, 0.03, 0.02],
            "sales_channel_id": [2, 1, 1],
        }
    )
    out = load_star.transform_transactions(chunk, {"keep": 7})
    assert out["customer_key"].tolist() == [7, 7]
    assert out["date_key"].tolist() == [20190102, 20190104]
    assert out["price"].tolist() == [0.050847, 0.02]
    assert "customer_id" not in out.columns


def _weekly():
    weeks = [20200106, 20200113, 20200120, 20200127, 20200203, 20200210]
    rows = [(w, a, u) for a in (1, 2) for w, u in zip(weeks, [5, 0, 8, 3, 6, 4])]
    return pd.DataFrame(rows, columns=["week_key", "article_id", "units"])


def test_stock_is_synthetic_reproducible_and_non_negative():
    a = load_star.generate_stock(_weekly(), seed=42)
    b = load_star.generate_stock(_weekly(), seed=42)
    pd.testing.assert_frame_equal(a, b)
    assert len(a) == 12
    assert (a["stock_units"] >= 0).all()
    assert a["is_synthetic"].all()
    assert set(a["generator_version"]) == {load_star.STOCK_GENERATOR_VERSION}
    assert not a.duplicated(["date_key", "article_id"]).any()


def test_stock_changes_with_seed():
    a = load_star.generate_stock(_weekly(), seed=1)
    b = load_star.generate_stock(_weekly(), seed=2)
    assert a["stock_units"].tolist() != b["stock_units"].tolist()


def test_schema_has_star_tables_and_no_personal_columns():
    sql = (ROOT / "sql" / "01_schema.sql").read_text(encoding="utf-8").lower()
    for table in ("dim_date", "dim_channel", "dim_article", "dim_customer", "fact_sales", "fact_stock"):
        assert f"create table retail.{table}" in sql
    columns = set(
        re.findall(r"^\s+([a-z_]+)\s+(?:integer|bigint|smallint|text|date|boolean|numeric)", sql, re.MULTILINE)
    )
    assert {"customer_key", "age_band", "price", "stock_units", "is_synthetic"} <= columns
    assert not columns & {"customer_id", "postal_code", "age", "fn", "active"}


def test_reader_url_escapes_password(monkeypatch):
    from app.db.database import reader_url

    monkeypatch.setenv("POSTGRES_DB", "fashionbi")
    monkeypatch.setenv("POSTGRES_READONLY_PASSWORD", "p@ss:w/rd")
    monkeypatch.delenv("POSTGRES_HOST", raising=False)
    monkeypatch.delenv("POSTGRES_PORT", raising=False)
    url = reader_url()
    assert url.username == "retailbi_reader"
    assert url.password == "p@ss:w/rd"
    assert (url.host, url.port) == ("127.0.0.1", 5433)
    assert "p@ss" not in repr(url)  # le mot de passe est masqué dans les logs


def test_reader_url_requires_password(monkeypatch):
    from app.db.database import reader_url

    monkeypatch.setenv("POSTGRES_DB", "fashionbi")
    monkeypatch.delenv("POSTGRES_READONLY_PASSWORD", raising=False)
    with pytest.raises(RuntimeError):
        reader_url()
