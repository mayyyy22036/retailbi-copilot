"""Tests d'intégration de l'API (FastAPI + SSE) : LLM, RAG et base simulés, aucun appel réseau."""

import json
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
os.environ["PRELOAD_RAG"] = "0"

from fakes_s4 import LLMCopilot, ScriptedLLM, fake_retrieve

from app import main
from app.services.text_to_sql import CopilotService

GOOD_SQL = (
    "```sql\nSELECT colour_group_name, count(*) AS units FROM fact_sales JOIN dim_article "
    "USING (article_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 2\n```"
)


def parse_sse(body: str) -> list[tuple[str, dict]]:
    events, name = [], None
    for line in body.splitlines():
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:") and name:
            events.append((name, json.loads(line[5:].strip())))
            name = None
    return events


@pytest.fixture
def executor():
    ex = AsyncMock()
    ex.run.return_value = (["colour_group_name", "units"], [["Black", 120], ["White", 80]])
    return ex


@pytest.fixture
def client_factory(executor):
    def make(*llm_replies):
        service = LLMCopilot(fake_retrieve, ScriptedLLM(*llm_replies), executor)
        main.app.dependency_overrides[main.get_service] = lambda: service
        main.app.dependency_overrides[main.get_executor] = lambda: executor
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test")

    yield make
    main.app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_chat_stream_returns_sse_events(client_factory):
    async with client_factory(GOOD_SQL, "Black est en tête avec 120 unités.") as client:
        resp = await client.post("/chat/stream", json={"question": "Top couleurs ?"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(resp.text)
    names = [n for n, _ in events]
    assert names[:3] == ["retrieval", "sql", "rows"] and names[-1] == "done"
    assert "token" in names
    rows = dict(events)["rows"]
    assert rows["rows"][0] == ["Black", 120]
    assert dict(events)["done"]["answer"] == "Black est en tête avec 120 unités."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"question": "ab"},
        {"question": "x" * 501},
        {"question": "???"},
        {"question": "ok ok", "mode": "pirate"},
        {"question": "ok ok", "extra": 1},
    ],
)
async def test_chat_rejects_invalid_requests(client_factory, payload):
    async with client_factory() as client:
        resp = await client.post("/chat/stream", json=payload)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_sql_endpoint_validates_before_executing(client_factory, executor):
    async with client_factory() as client:
        bad = await client.post("/sql", json={"sql": "DELETE FROM fact_sales"})
        good = await client.post("/sql", json={"sql": "SELECT colour_group_name FROM dim_article"})
    assert bad.status_code == 400 and "SELECT" in bad.json()["detail"]
    assert good.status_code == 200
    body = good.json()
    assert body["limit_added"] is True and body["sql"].endswith("LIMIT 200")
    executor.run.assert_awaited_once()


@pytest.mark.asyncio
async def test_schema_lists_whitelist(client_factory):
    async with client_factory() as client:
        resp = await client.get("/schema")
    assert "fact_sales" in resp.json() and "customer_key" in resp.json()["dim_customer"]


@pytest.mark.asyncio
async def test_health_reports_each_dependency(client_factory, monkeypatch):
    monkeypatch.setattr(main, "check_postgres", AsyncMock(return_value="ok"))
    monkeypatch.setattr(main, "check_qdrant", AsyncMock(return_value="erreur : ConnectError"))
    async with client_factory() as client:
        resp = await client.get("/health")
    body = resp.json()
    assert resp.status_code == 200
    assert body["status"] == "degraded" and body["postgres"] == "ok"
