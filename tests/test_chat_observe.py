"""US-09 + US-10 sur la vraie route POST /api/v1/chat/stream : cache, trace, mémoire de conversation, bouton Stop.

Aucun réseau : service du copilote simulé (événements de la S4) ou vrai CopilotService avec un LLM écrit à
l'avance ; cache sur MemoryBackend (pas de Redis) ; traces en mémoire.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.routers import chat_v1
from app.services import pipeline
from app.services.observability import TraceRecorder
from app.services.semantic_cache import CacheConfig, MemoryBackend, SemanticCache

URL = "/api/v1/chat/stream"


class ScriptedLLM:
    name = "faux-llm"
    model = "faux-llm"

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls = 0

    async def stream(self, messages: list[dict[str, Any]]) -> AsyncIterator[str]:
        self.calls += 1
        reply = self.replies.pop(0) if self.replies else "Réponse."
        for i in range(0, len(reply), 6):
            yield reply[i : i + 6]


class FakeService:
    """Même contrat que CopilotService.stream (événements retrieval / sql / rows / token / done / error)."""

    def __init__(self, llm: Any, sql: bool = True, fail: bool = False) -> None:
        self.llm, self.sql, self.fail = llm, sql, fail
        self.questions: list[str] = []

    async def stream(self, question: str, mode: str = "auto", session_id: str | None = None) -> AsyncIterator[dict]:
        self.questions.append(question)
        yield {
            "type": "retrieval",
            "chunks": [],
            "contexts": [],
            "timings": {"encode_ms": 50.0, "dense_ms": 10.0, "sparse_ms": 2.0, "rrf_ms": 1.0, "rerank_ms": 300.0},
        }
        if self.fail:
            yield {"type": "error", "stage": "llm", "message": "LLM indisponible"}
            return
        if self.sql:
            sql = "".join([p async for p in self.llm.stream([{"role": "user", "content": "x" * 400}])])
            yield {"type": "sql", "sql": sql, "tables": ["fact_sales"]}
            yield {"type": "rows", "columns": ["couleur", "unites"], "rows": [["Black", 120]], "row_count": 1}
        parts = []
        async for token in self.llm.stream([{"role": "user", "content": "y" * 800}]):
            parts.append(token)
            yield {"type": "token", "text": token}
        yield {
            "type": "done",
            "answer": "".join(parts),
            "kind": "sql" if self.sql else "doc",
            "sql": None,
            "timings": {"sql_exec_ms": 40.0, "answer_ms": 120.0, "ttft_ms": 500.0, "total_ms": 700.0},
        }


def setup(service: Any, embed: Any = None, threshold: float = 0.95) -> tuple[FastAPI, pipeline.Observability]:
    cache = SemanticCache(MemoryBackend(), CacheConfig(threshold=threshold), embed, data_fingerprint="test")
    obs = pipeline.Observability(TraceRecorder(path=None), cache)
    pipeline.reset_observability(obs)
    app = FastAPI()
    app.include_router(chat_v1.router)
    app.dependency_overrides[chat_v1.get_copilot_service] = lambda: service
    return app, obs


async def ask(app: FastAPI, prompt: str, session_id: str = "s1") -> list[dict[str, Any]]:
    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
        client.stream("POST", URL, json={"prompt": prompt, "session_id": session_id}) as resp,
    ):
        assert resp.status_code == 200
        packets = [json.loads(line[5:]) async for line in resp.aiter_lines() if line.startswith("data:")]
    await pipeline.drain_background()
    return packets


def done_of(packets: list[dict[str, Any]]) -> dict[str, Any]:
    return next(p for p in packets if p["type"] == "done")


def text_of(packets: list[dict[str, Any]]) -> str:
    return "".join(p["content"] for p in packets if p["type"] == "token")


@pytest.fixture(autouse=True)
def _clean_state() -> Any:
    from app.services.conversation import STORE

    STORE.clear()
    yield
    pipeline.reset_observability()
    STORE.clear()


async def test_miss_then_exact_hit_replays_the_same_answer() -> None:
    llm = ScriptedLLM("SELECT 1", "Le noir arrive en tête avec 120 unités.")
    app, obs = setup(FakeService(llm))
    first = await ask(app, "Quelle couleur se vend le plus ?")
    second = await ask(app, "quelle couleur se vend le plus")
    assert llm.calls == 2  # la 2e question n'a appelé ni le LLM ni la base
    assert text_of(second) == text_of(first) == "Le noir arrive en tête avec 120 unités."
    assert [p["type"] for p in second if p["type"] in ("sql", "rows")] == ["sql", "rows"]  # preuve SQL conservée
    d1, d2 = done_of(first), done_of(second)
    assert d1["cache"]["hit"] is False and d2["cache"]["hit"] is True and d2["cache"]["kind"] == "exact"
    assert d2["usage"]["input_tokens"] == 0 and d2["trace_id"] != d1["trace_id"]
    assert d2["ttft_ms"] < 50  # US-10 : réponse en moins de 50 ms (hors réseau)
    assert obs.cache is not None and obs.cache.stats.as_dict()["hits_exact"] == 1


async def test_trace_has_steps_tokens_and_cost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PRICE_INPUT_PER_MTOK", "1")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_PER_MTOK", "2")
    app, obs = setup(FakeService(ScriptedLLM("SELECT 1", "Réponse chiffrée.")))
    done = done_of(await ask(app, "Top couleurs en 2020 ?"))
    trace = obs.recorder.recent(1)[0]
    assert set(trace["steps"]) >= {"embedding", "retrieval", "rerank", "sql_generation", "sql_execution", "synthesis"}
    assert trace["steps"]["rerank"] == 300.0 and trace["steps"]["sql_execution"] == 40.0
    assert trace["input_tokens"] == 300 and trace["output_tokens"] == 2 + 4  # 1200 caractères / 4 ; sorties
    assert trace["cost_usd"] == pytest.approx(300 / 1e6 + 6 * 2 / 1e6)
    assert done["usage"]["estimated"] is True and done["timings"]["steps"]["rerank"] == 300.0
    assert trace["answer_kind"] == "sql" and trace["sql"] == "SELECT 1" and trace["row_count"] == 1


async def test_semantic_hit_with_embedder() -> None:
    vectors = {
        "Quelle couleur se vend le plus ?": [1.0, 0.0],
        "Quelle est la couleur qui se vend le plus ?": [0.98, 0.1],
    }
    llm = ScriptedLLM("SELECT 1", "Le noir.")
    app, _ = setup(FakeService(llm), embed=lambda q: vectors[q])
    await ask(app, "Quelle couleur se vend le plus ?")
    done = done_of(await ask(app, "Quelle est la couleur qui se vend le plus ?"))
    assert done["cache"]["kind"] == "semantic" and done["cache"]["similarity"] >= 0.95
    assert llm.calls == 2


async def test_errors_are_never_cached() -> None:
    service = FakeService(ScriptedLLM(), fail=True)
    app, obs = setup(service)
    await ask(app, "Quel est le CA ?")
    await ask(app, "Quel est le CA ?")
    assert len(service.questions) == 2
    assert [t["status"] for t in obs.recorder.recent(2)] == ["error", "error"]
    assert obs.recorder.recent(1)[0]["error_stage"] == "llm"


async def test_followups_bypass_the_cache() -> None:
    from app.services.conversation import STORE, Turn

    service = FakeService(ScriptedLLM("Réponse 1", "Réponse 2"), sql=False)
    app, obs = setup(service)
    STORE.put("s1", Turn("CA par mois", "SELECT 1", ["mois"], [[1]]))
    await ask(app, "Analyse ces résultats")
    await ask(app, "Analyse ces résultats")
    assert len(service.questions) == 2
    assert obs.cache is not None and obs.cache.stats.bypassed == 2
    assert obs.recorder.recent(1)[0]["cache"]["bypass"]


async def test_cache_hit_restores_the_conversation_turn() -> None:
    """Le fil « toute analyse » relance à partir du tour enregistré : une réponse du cache doit le remettre."""
    from app.services.conversation import STORE, Turn

    class TurnService(FakeService):
        async def stream(self, question: str, mode: str = "auto", session_id: str | None = None) -> AsyncIterator[dict]:
            async for event in super().stream(question, mode, session_id):
                if event["type"] == "done":
                    STORE.put(session_id, Turn(question, "SELECT couleur", ["couleur"], [["Black"]], answer="Noir"))
                yield event

    app, _ = setup(TurnService(ScriptedLLM("SELECT couleur", "Noir.")))
    await ask(app, "Quelle couleur se vend le plus ?", session_id="a")
    await ask(app, "quelle couleur se vend le plus", session_id="b")  # autre conversation, servie par le cache
    restored = STORE.get("b")
    assert restored is not None and restored.sql == "SELECT couleur"
    assert restored.question == "quelle couleur se vend le plus"


async def test_cancelled_stream_is_traced() -> None:
    app, obs = setup(FakeService(ScriptedLLM("SELECT 1", "Une longue réponse " * 20)))
    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
        client.stream("POST", URL, json={"prompt": "Quel est le CA ?"}) as resp,
    ):
        async for line in resp.aiter_lines():
            if '"token"' in line:
                break  # bouton Stop
    await pipeline.drain_background()
    traces = obs.recorder.recent(5)
    assert traces and traces[0]["status"] in ("cancelled", "ok")
    assert obs.cache is not None and obs.cache.stats.stores <= 1


async def test_real_copilot_service_doc_question() -> None:
    """Intégration avec le vrai CopilotService (S4) : question de définition, puis même question (cache)."""
    from unittest.mock import AsyncMock

    from app.services.text_to_sql import CopilotService

    async def retrieve(question: str) -> dict[str, Any]:
        return {
            "chunks": [
                {
                    "chunk_id": "g1",
                    "doc_id": "glossaire_kpi",
                    "section": "Panier moyen (proxy)",
                    "parent_id": "p1",
                    "content": "Panier = (client, jour).",
                    "scores": {"cross": 0.9},
                }
            ],
            "contexts": ["## Panier moyen (proxy)\n\nPanier = (client, jour)."],
            "timings": {"encode_ms": 20.0, "dense_ms": 5.0, "sparse_ms": 1.0, "rrf_ms": 0.5, "rerank_ms": 80.0},
        }

    llm = ScriptedLLM("AUCUNE_REQUETE", "Un panier est un couple (client, jour) [1].")
    service = CopilotService(retrieve, llm, AsyncMock())
    app, obs = setup(service)
    first = await ask(app, "Comment est défini un panier ?")
    second = await ask(app, "Comment est défini un panier ?")
    assert text_of(first) == text_of(second) == "Un panier est un couple (client, jour) [1]."
    assert done_of(second)["cache"]["hit"] is True and llm.calls == 2
    assert [p["type"] for p in second].count("sources") == 1  # le Source Drawer garde ses extraits
    trace = obs.recorder.recent(2)[1]
    assert trace["steps"]["rerank"] == 80.0 and trace["llm_calls"][0]["name"] == "sql_generation"


def test_tests_never_use_real_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sous pytest, l'API construit son état sans Redis ni fichier de traces (sauf OBSERVABILITY_IN_TESTS=1)."""
    import asyncio

    pipeline.reset_observability()
    monkeypatch.delenv("OBSERVABILITY_IN_TESTS", raising=False)
    obs = asyncio.run(pipeline.get_observability())
    assert obs.cache is None and obs.recorder.path is None and obs.recorder.exporter is None


async def test_metrics_and_cache_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.routers import insights

    app, _ = setup(FakeService(ScriptedLLM("SELECT 1", "A.", "SELECT 1", "B.")))
    app.include_router(insights.router)
    await ask(app, "Quel est le CA ?")
    await ask(app, "Quel est le CA ?")
    monkeypatch.setenv("CACHE_ADMIN_TOKEN", "secret-test")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        metrics = (await client.get("/api/v1/metrics")).json()
        assert metrics["requests"] == 2 and metrics["cache_hit_rate"] == 0.5
        assert metrics["cache"]["hits_exact"] == 1 and metrics["targets"]["ttft_ms"] == 800.0
        assert metrics["steps"]["rerank"]["p50"] == 300.0
        traces = (await client.get("/api/v1/metrics/traces?last=1")).json()["traces"]
        assert traces[0]["cache"]["hit"] is True
        assert (await client.post("/api/v1/cache/invalidate")).status_code == 403
        ok = await client.post("/api/v1/cache/invalidate", headers={"X-Admin-Token": "secret-test"})
        assert ok.json() == {"invalidated": True, "generation": 1}
    done = done_of(await ask(app, "Quel est le CA ?"))
    assert done["cache"]["hit"] is False  # après invalidation : recalculé
