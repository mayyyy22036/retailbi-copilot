"""Explications (US-22), intentions et routes /api/v1 : base simulée, aucun LLM, aucun réseau."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fakes_analytics import FakeAnalyticsExecutor

from app.routers import analytics_v1
from app.services.analytics.service import AnalyticsService, detect_intent, rules_section

COLUMN_NAME = re.compile(r"\b[a-z]+_[a-z_]+\b")  # unites_apres, colour_group_name...


async def collect(stream: AsyncIterator[dict[str, Any]]) -> list[dict[str, Any]]:
    return [packet async for packet in stream]


def answer(packets: list[dict[str, Any]]) -> str:
    return "".join(p["content"] for p in packets if p["type"] == "token")


@pytest.fixture
def service() -> AnalyticsService:
    return AnalyticsService(FakeAnalyticsExecutor(), cache_seconds=60)


@pytest.mark.parametrize(
    ("question", "kind", "article"),
    [
        ("Pourquoi l'article 706016001 est-il en alerte ?", "explain_alert", 706016001),
        ("Explique-moi l'alerte rupture du Jade HW Skinny", "explain_alert", None),
        ("Quels articles risquent une rupture ?", "alerts", None),
        ("Prévision des ventes de Trousers pour les 2 prochaines semaines", "forecast", None),
        ("Quelles couleurs sont en hausse ce mois-ci ?", "trends", None),
        ("Quels rayons sont en baisse d'une semaine à l'autre ?", "trends", None),
        ("Quel est le chiffre d'affaires par canal en août 2020 ?", None, None),
        ("Comment définit-on le panier moyen ?", None, None),
    ],
)
def test_detect_intent(question: str, kind: str | None, article: int | None) -> None:
    intent = detect_intent(question)
    assert (intent.kind if intent else None) == kind
    if intent and article:
        assert intent.article_id == article


def test_intent_details() -> None:
    intent = detect_intent("Prévision des ventes de Trousers pour les 2 prochaines semaines")
    assert intent and intent.horizon == 14
    intent = detect_intent("Quels rayons sont en baisse d'une semaine à l'autre ?")
    assert intent and (intent.axis, intent.granularity, intent.direction) == ("rayon", "semaine", "baisse")


async def test_explain_alert_stream_cites_sql_forecast_and_rule(service: AnalyticsService) -> None:
    packets = await collect(service.stream_explain(706016001))
    kinds = [p["type"] for p in packets]
    assert kinds[0] == "status" and kinds[-1] == "done"
    assert kinds.index("sql") < kinds.index("rows") < kinds.index("sources") < kinds.index("token")
    sources = next(p for p in packets if p["type"] == "sources")["citations"]
    assert [c["index"] for c in sources] == [1, 2, 3]
    assert sources[0]["metadata"]["kind"] == "sql" and sources[0]["metadata"]["synthetic"] is True
    assert "Holt-Winters" in sources[1]["content_snippet"] and "naïve" in sources[1]["content_snippet"]
    assert "couverture" in sources[2]["content_snippet"]
    text = answer(packets)
    assert text.startswith("**Jade HW Skinny** (catégorie Trousers, couleur Black) est en alerte :")
    for fact in ("[1]", "[2]", "[3]", "30 unités", "lundi 21 septembre 2020", "synthétique", "décision"):
        assert fact in text
    assert not COLUMN_NAME.search(text)
    done = packets[-1]
    assert done["answer_kind"] == "sql" and done["ttft_ms"] is not None


async def test_explain_by_name_and_unknown_article(service: AnalyticsService) -> None:
    by_name = answer(await collect(service.stream_ask("Pourquoi le 7p Basic Shaftless est en rupture ?")))
    assert "**7p Basic Shaftless**" in by_name and "en rupture" in by_name
    unknown = answer(await collect(service.stream_explain(610776002)))
    assert "n'est pas en alerte" in unknown


async def test_alerts_summary_and_cache(service: AnalyticsService) -> None:
    executor = service.executor
    assert isinstance(executor, FakeAnalyticsExecutor)
    text = answer(await collect(service.stream_ask("Quels articles sont en alerte de rupture ?")))
    assert text.startswith("**2 articles** sur 3 suivis") and "1 en rupture" in text
    n_queries = len(executor.queries)
    await service.alerts()
    assert len(executor.queries) == n_queries  # résultat en cache : pas de nouvelle requête


async def test_trends_and_forecast_answers(service: AnalyticsService) -> None:
    trends = answer(await collect(service.stream_ask("Quelles couleurs sont en hausse d'un mois à l'autre ?")))
    assert trends.startswith("**Light Pink** est la couleur qui progresse le plus")
    forecast_packets = await collect(service.stream_ask("Prévision des ventes de Trousers sur 14 jours"))
    text = answer(forecast_packets)
    assert text.startswith("Pour la catégorie « Trousers », la prévision est de")
    sql = next(p for p in forecast_packets if p["type"] == "sql")["sql"]
    assert "a.product_type_name = 'Trousers'" in sql
    assert not COLUMN_NAME.search(text)


async def test_unrecognized_question_gets_help(service: AnalyticsService) -> None:
    assert "en hausse" in answer(await collect(service.stream_ask("bonjour")))


def test_rules_section_reads_the_corpus() -> None:
    assert "ALERT_COVERAGE_DAYS" in rules_section("Alertes de rupture proche")
    assert rules_section("Section absente") == "Section absente"


# --------------------------------------------------------------------------- #
# Routes HTTP (ASGITransport : aucun port ouvert)
# --------------------------------------------------------------------------- #
@pytest.fixture
def client(service: AnalyticsService) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(analytics_v1.router)
    app.dependency_overrides[analytics_v1.get_analytics_service] = lambda: service
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_get_routes(client: httpx.AsyncClient) -> None:
    async with client:
        alerts = (await client.get("/api/v1/alerts", params={"threshold_days": 7, "limit": 1})).json()
        assert alerts["alert_count"] == 2 and len(alerts["alerts"]) == 1 and alerts["synthetic_stock"] is True
        trends = (await client.get("/api/v1/trends", params={"axis": "couleur", "granularity": "mois"})).json()
        assert trends["rows"][0]["label"] == "Light Pink" and trends["min_units"] == 10
        fc = (await client.get("/api/v1/forecast", params={"horizon": 7})).json()
        assert len(fc["forecast"]) == 7 and fc["backtest_mae"] is not None
        assert (await client.get("/api/v1/forecast", params={"axis": "couleur"})).status_code == 422
        assert (await client.get("/api/v1/trends", params={"axis": "prod_name"})).status_code == 422
        assert (await client.get("/api/v1/alerts", params={"threshold_days": 0})).status_code == 422


async def test_explain_stream_route(client: httpx.AsyncClient) -> None:
    async with client:
        resp = await client.post(
            "/api/v1/alerts/explain/stream", json={"prompt": "Pourquoi ?", "article_id": 706016001}
        )
    packets = [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]
    assert resp.status_code == 200 and packets[-1]["type"] == "done"
    assert "Jade HW Skinny" in answer(packets)


async def test_stream_errors_become_error_packets(client: httpx.AsyncClient, service: AnalyticsService) -> None:
    async def boom(_: str) -> tuple[list[str], list[list[Any]]]:
        raise RuntimeError("base coupée")

    service.executor.run = boom  # type: ignore[method-assign,assignment]
    service._alerts.clear()
    async with client:
        resp = await client.post("/api/v1/analytics/ask/stream", json={"prompt": "Quels articles en rupture ?"})
        assert (await client.get("/api/v1/alerts", params={"refresh": True})).status_code == 503
    packets = [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]
    assert packets[-1]["type"] == "error" and "base coupée" in packets[-1]["message"]


def test_request_validation() -> None:
    with pytest.raises(ValueError):
        analytics_v1.StreamRequest(prompt="ok", article_id=None)
    with pytest.raises(ValueError):
        analytics_v1.StreamRequest(prompt="question valide", unknown=1)  # type: ignore[call-arg]


def test_chat_hook_only_takes_analytics_questions(monkeypatch: pytest.MonkeyPatch, service: AnalyticsService) -> None:
    monkeypatch.setattr(analytics_v1, "_service", lambda: service)
    assert analytics_v1.chat_hook("Quel est le panier moyen par canal ?") is None
    # les hausses / tendances restent au moteur Text-to-SQL (relances de conversation)
    assert analytics_v1.chat_hook("Quelles couleurs sont en hausse ce mois-ci ?") is None
    assert analytics_v1.chat_hook("Quels articles sont en alerte ?") is not None
    assert analytics_v1.chat_hook("Prévision des ventes pour les 7 prochains jours") is not None
