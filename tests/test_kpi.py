"""US-19 : KPI (définitions du glossaire, calculs, croissance) et routes /api/v1/kpi, sans PostgreSQL."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.routers import insights
from app.services import kpi

ROOT = Path(__file__).resolve().parents[1]

GLOSSARY = """---
doc_id: glossaire_kpi
---

# Glossaire

## Chiffre d'affaires (CA)

Le chiffre d'affaires est la somme des prix des lignes de vente sur la période étudiée.

Formule : `CA = SUM(price)` sur `fact_sales`, filtré sur la période.

Attention : prix normalisés.

## Volume de ventes (unités)

Le volume de ventes est le nombre d'unités vendues sur la période.

Formule : `volume = COUNT(*)` sur `fact_sales`.

## Prix moyen

Le prix moyen est la moyenne des prix des lignes de vente de la période.

Formule : `prix_moyen = AVG(price)`, ou `CA / volume`.

## Clients actifs

Les clients actifs sont les clients distincts ayant au moins un achat sur la période.

Formule : `clients_actifs = COUNT(DISTINCT customer_key)`.

## Panier moyen (proxy)

Nous approchons un panier par le couple (client, jour).

Formules : `paniers = COUNT(DISTINCT (customer_key, date_key))`, `panier_moyen = CA / paniers`.

## Croissance période sur période

La croissance compare une valeur à celle de la période précédente de même durée.

Formule : `croissance = (V_t - V_(t-1)) / V_(t-1)`, où V est le volume ou le CA.

## Rotation du stock

La rotation du stock mesure combien de fois le stock est écoulé sur la période.

Formule : `rotation = unités vendues sur la période / stock moyen sur la période`.
"""


# --------------------------------------------------------------------------- #
# Définitions = glossaire
# --------------------------------------------------------------------------- #
def test_definitions_are_read_verbatim_from_the_glossary() -> None:
    defs = {d["id"]: d for d in kpi.load_definitions(GLOSSARY)}
    assert set(defs) == {"ca", "volume", "prix_moyen", "panier_moyen", "clients_actifs", "rotation_stock", "croissance"}
    assert defs["ca"]["formula"] == "`CA = SUM(price)` sur `fact_sales`, filtré sur la période."
    assert defs["ca"]["definition"].startswith("Le chiffre d'affaires est la somme")
    assert defs["ca"]["notes"] == "Attention : prix normalisés."
    assert defs["rotation_stock"]["synthetic"] is True
    assert all(d["source"] == "glossaire_kpi.md" for d in defs.values())


def test_missing_section_is_reported_not_invented() -> None:
    defs = {d["id"]: d for d in kpi.load_definitions("## Prix moyen\n\nTexte.\n\nFormule : `AVG(price)`.\n")}
    assert defs["ca"]["formula"] is None and defs["ca"]["source"] == "absent du glossaire"
    assert defs["prix_moyen"]["formula"] == "`AVG(price)`."


def _sql_formulas() -> str:
    return re.sub(r"\s+", " ", (ROOT / "sql" / "03_kpi_views.sql").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "expression",
    ["SUM(price)", "COUNT(*)", "COUNT(DISTINCT (customer_key, date_key))", "COUNT(DISTINCT customer_key)"],
)
def test_materialized_view_uses_the_glossary_formulas(expression: str) -> None:
    assert expression in GLOSSARY
    assert expression in _sql_formulas()


def test_real_glossary_contains_every_kpi() -> None:
    path = ROOT / "data" / "raw" / "corpus" / "glossaire_kpi.md"
    if not path.exists():
        pytest.skip("glossaire absent (corpus hors du dépôt)")
    text = path.read_text(encoding="utf-8")
    defs = kpi.load_definitions(text)
    assert all(d["formula"] for d in defs), [d["id"] for d in defs if not d["formula"]]
    for expression in ("COUNT(DISTINCT customer_key)", "COUNT(DISTINCT (customer_key, date_key))"):
        assert expression in text, f"glossaire pas aligné sur la base : {expression} (scripts/maj_corpus_s5.py)"


# --------------------------------------------------------------------------- #
# Calculs
# --------------------------------------------------------------------------- #
def row(
    start: str,
    end: str,
    ca: float,
    volume: int,
    paniers: int,
    clients: int,
    covered: int,
    days: int,
    stocked: int = 0,
    stock: float | None = None,
    channel: int = 0,
) -> dict[str, Any]:
    return {
        "period_start": date.fromisoformat(start),
        "period_end": date.fromisoformat(end),
        "channel_id": channel,
        "ca": ca,
        "volume": volume,
        "paniers": paniers,
        "clients_actifs": clients,
        "days_covered": covered,
        "days_in_period": days,
        "unites_articles_stockes": stocked,
        "stock_moyen": stock,
        "stock_days": days if stock else 0,
    }


JULY = row("2020-07-01", "2020-07-31", 600.0, 12000, 10000, 3000, 31, 31, 3000, 4000.0)
AUGUST = row("2020-08-01", "2020-08-31", 630.0, 12600, 10500, 2900, 31, 31, 3300, 4400.0)
SEPT = row("2020-09-01", "2020-09-30", 440.0, 8800, 7000, 2500, 22, 30, 2000, 4500.0)


def test_derive_computes_ratios_from_sums() -> None:
    out = kpi.derive(AUGUST)
    assert out["prix_moyen"] == pytest.approx(0.05)
    assert out["panier_moyen"] == pytest.approx(0.06)
    assert out["rotation_stock"] == pytest.approx(0.75)
    assert out["complete"] is True and out["period_start"] == "2020-08-01"
    assert kpi.derive(SEPT)["complete"] is False  # 22 jours sur 30
    assert kpi.derive(AUGUST, channel=1)["rotation_stock"] is None  # stock non ventilé par canal


def test_growth_follows_the_glossary() -> None:
    assert kpi.growth_pct(630.0, 600.0) == 5.0
    assert kpi.growth_pct(10.0, 0.0) is None  # « ne pas afficher 100 % »
    assert kpi.growth_pct(None, 5.0) is None


def test_totals_sum_additive_kpis_only() -> None:
    total = kpi.totals([JULY, AUGUST])
    assert total["ca"] == 1230.0 and total["volume"] == 24600
    assert total["panier_moyen"] == pytest.approx(1230 / 20500, abs=1e-4)
    assert total["clients_actifs"] is None and "clients_actifs" in total["non_additive"]
    assert kpi.totals([AUGUST])["clients_actifs"] == 2900


def test_summary_compares_the_last_two_complete_periods() -> None:
    result = kpi.summary([SEPT, JULY, AUGUST], definitions=kpi.load_definitions(GLOSSARY))
    assert result["period"] == {"start": "2020-08-01", "end": "2020-08-31"}  # septembre incomplet : ignoré
    assert result["previous_period"] == {"start": "2020-07-01", "end": "2020-07-31"}
    ca = next(k for k in result["kpis"] if k["id"] == "ca")
    assert (ca["value"], ca["previous"], ca["growth_pct"]) == (630.0, 600.0, 5.0)
    assert ca["formula"].startswith("`CA = SUM(price)`")
    rotation = next(k for k in result["kpis"] if k["id"] == "rotation_stock")
    assert rotation["synthetic"] is True


def test_summary_without_previous_period() -> None:
    result = kpi.summary([AUGUST])
    assert result["previous_period"] is None and all(k["growth_pct"] is None for k in result["kpis"])
    assert kpi.summary([SEPT])["period"] is None


@pytest.mark.parametrize(("raw", "expected"), [("Mois", "mois"), ("week", "semaine"), ("année", "annee")])
def test_grain_aliases(raw: str, expected: str) -> None:
    assert kpi.normalize_grain(raw) == expected


# --------------------------------------------------------------------------- #
# Routes (dépôt simulé, aucune base)
# --------------------------------------------------------------------------- #
class FakeRepo:
    def __init__(self, rows: list[dict[str, Any]], error: Exception | None = None) -> None:
        self.rows, self.error = rows, error
        self.calls: list[tuple[Any, ...]] = []

    async def fetch(self, grain: str, start: date | None, end: date | None, channel: int) -> list[dict[str, Any]]:
        self.calls.append((grain, start, end, channel))
        if self.error:
            raise self.error
        return self.rows

    async def data_range(self) -> dict[str, Any]:
        return {"first_day": "2018-09-20", "last_day": "2020-09-22", "refreshed_at": None}


def make_app(repo: FakeRepo, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FastAPI:
    glossary = tmp_path / "glossaire_kpi.md"
    glossary.write_text(GLOSSARY, encoding="utf-8")
    monkeypatch.setenv("KPI_GLOSSARY_PATH", str(glossary))
    insights._DEFINITIONS.clear()
    app = FastAPI()
    app.include_router(insights.router)
    app.dependency_overrides[insights.get_repository] = lambda: repo
    return app


async def get(app: FastAPI, url: str) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await client.get(url)


async def test_kpi_series_route(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = FakeRepo([JULY, AUGUST])
    resp = await get(make_app(repo, monkeypatch, tmp_path), "/api/v1/kpi?grain=month&start=2020-07-01&channel=1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["grain"] == "mois" and body["channel_label"] == "Canal 1"
    assert [s["period_start"] for s in body["series"]] == ["2020-07-01", "2020-08-01"]
    assert body["totals"]["ca"] == 1230.0
    assert repo.calls == [("mois", date(2020, 7, 1), None, 1)]


async def test_kpi_summary_and_definitions_routes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app = make_app(FakeRepo([JULY, AUGUST, SEPT]), monkeypatch, tmp_path)
    summary = (await get(app, "/api/v1/kpi/summary?grain=mois")).json()
    assert summary["period"]["start"] == "2020-08-01" and len(summary["kpis"]) == 6
    defs = (await get(app, "/api/v1/kpi/definitions")).json()
    assert defs["source"] == "glossaire_kpi.md" and len(defs["kpis"]) == 7


async def test_kpi_route_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app = make_app(FakeRepo([]), monkeypatch, tmp_path)
    assert (await get(app, "/api/v1/kpi?grain=decennie")).status_code == 422
    assert (await get(app, "/api/v1/kpi?channel=3")).status_code == 422
    assert (await get(app, "/api/v1/kpi?start=2020-09-01&end=2020-08-01")).status_code == 422
    broken = make_app(FakeRepo([], RuntimeError('relation "mv_kpi" does not exist')), monkeypatch, tmp_path)
    resp = await get(broken, "/api/v1/kpi")
    assert resp.status_code == 503 and "kpi_views.py --create" in resp.json()["detail"]
