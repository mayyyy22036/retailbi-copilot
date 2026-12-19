"""Séance 6, niveau 2 de la pyramide : tests d'intégration de l'API FastAPI et du flux SSE.

httpx.AsyncClient + ASGITransport : l'application tourne en mémoire, aucun port, aucun réseau.
Le pipeline est complet (route -> CopilotService -> RAGEngine -> LLM) mais Qdrant, les modèles,
le LLM et PostgreSQL sont des doublures (voir conftest.py).
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from conftest import DOC_ANSWER, GOOD_SQL, ScriptedLLM

from app import main
from app.routers import chat_v1

STREAM_URL = "/api/v1/chat/stream"


async def read_packets(response: httpx.Response) -> list[dict[str, Any]]:
    """Consomme le flux SSE ligne par ligne et décode chaque paquet ``data:`` (JSON)."""
    packets = []
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            raw = line[len("data:") :].strip()
            if raw:
                packets.append(json.loads(raw))
    return packets


async def stream_packets(client: httpx.AsyncClient, payload: dict[str, Any]) -> list[dict[str, Any]]:
    async with client.stream("POST", STREAM_URL, json=payload) as response:
        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]
        return await read_packets(response)


@pytest.fixture(autouse=True)
def raw_scores(monkeypatch: pytest.MonkeyPatch) -> None:
    """Scores bruts du reranker simulé : on ignore un éventuel data/confidence_calibration.json local."""
    monkeypatch.setattr(chat_v1, "load_calibration", lambda: None)


# --------------------------------------------------------------------------- #
# Protocole SSE (consigne, étape 3)
# --------------------------------------------------------------------------- #
async def test_chat_stream_protocol(async_client: httpx.AsyncClient) -> None:
    payload = {"prompt": "Comment est défini le panier moyen ?", "top_k": 5}
    async with async_client.stream("POST", STREAM_URL, json=payload) as response:
        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]
        packets = await read_packets(response)

    types = [p["type"] for p in packets]
    for expected in ("status", "sources", "token", "done"):
        assert expected in types, f"paquet {expected} absent : {types}"
    # Ordre du cycle de vie : status en premier, done en dernier, sources avant le premier token.
    assert types[0] == "status"
    assert types[-1] == "done"
    assert types.index("sources") < types.index("token")


async def test_stream_tokens_rebuild_the_llm_answer(async_client: httpx.AsyncClient) -> None:
    packets = await stream_packets(async_client, {"prompt": "Comment est défini le panier moyen ?"})
    answer = "".join(p["content"] for p in packets if p["type"] == "token")
    assert answer == DOC_ANSWER
    done = packets[-1]
    assert done["answer_kind"] == "doc"
    assert done["total_latency_ms"] >= 0
    assert "retrieval_ms" in done["timings"] or "ttft_ms" in done


async def test_sources_carry_chunk_and_reranker_score(async_client: httpx.AsyncClient) -> None:
    packets = await stream_packets(async_client, {"prompt": "Comment est défini le panier moyen ?"})
    citations = next(p for p in packets if p["type"] == "sources")["citations"]
    assert citations, "aucune source envoyée au Source Drawer"
    first = citations[0]
    assert first["index"] == 1
    assert first["chunk_id"] == "glossaire_kpi-s01-c00"  # meilleur chunk du reranker simulé
    assert 0.0 <= first["score"] <= 1.0
    assert first["content_snippet"]


async def test_sql_question_streams_query_rows_and_sql_source(
    async_client: httpx.AsyncClient, make_service: Any, mock_sql_executor: AsyncMock
) -> None:
    service = make_service(ScriptedLLM(GOOD_SQL, "Black est en tête avec 120 unités."))
    main.app.dependency_overrides[chat_v1.get_copilot_service] = lambda: service
    packets = await stream_packets(async_client, {"prompt": "Quelles couleurs se vendent le plus ?"})
    types = [p["type"] for p in packets]
    assert {"sql", "rows", "token", "done"} <= set(types)
    sql_packet = next(p for p in packets if p["type"] == "sql")
    assert sql_packet["sql"].upper().startswith("SELECT")
    mock_sql_executor.run.assert_awaited_once()
    rows = next(p for p in packets if p["type"] == "rows")
    assert rows["rows"][0] == ["Black", 120]
    assert packets[-1]["answer_kind"] == "sql"


async def test_llm_failure_becomes_an_error_packet(async_client: httpx.AsyncClient, make_service: Any) -> None:
    class BrokenLLM:
        name = "llm-en-panne"

        async def stream(self, messages: list[dict[str, Any]]) -> Any:
            raise RuntimeError("Erreur LLM 429 : quota")
            yield ""  # pragma: no cover

    main.app.dependency_overrides[chat_v1.get_copilot_service] = lambda: make_service(BrokenLLM())
    packets = await stream_packets(async_client, {"prompt": "Quelles couleurs se vendent le plus ?"})
    assert packets[-1]["type"] == "error"
    assert packets[-1]["stage"] == "llm"


# --------------------------------------------------------------------------- #
# Validation Pydantic -> HTTP 422
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "payload",
    [
        {"prompt": ""},
        {"prompt": "   "},
        {"prompt": "Question valide", "top_k": 0},
        {"prompt": "Question valide", "top_k": 50},
        {"prompt": "Question valide", "champ_inconnu": 1},
        {},
    ],
)
async def test_invalid_payload_triggers_422(async_client: httpx.AsyncClient, payload: dict[str, Any]) -> None:
    response = await async_client.post(STREAM_URL, json=payload)
    assert response.status_code == 422


# --------------------------------------------------------------------------- #
# /health, /schema, service indisponible
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("pg", "qd", "status"), [("ok", "ok", "ok"), ("ok", "erreur : ConnectError", "degraded")])
async def test_health_reports_each_service(
    async_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, pg: str, qd: str, status: str
) -> None:
    monkeypatch.setattr(main, "check_postgres", AsyncMock(return_value=pg))
    monkeypatch.setattr(main, "check_qdrant", AsyncMock(return_value=qd))
    response = await async_client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == status
    assert data["postgres"] == pg
    assert data["qdrant"] == qd


async def test_health_checks_handle_down_services(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sans base ni Qdrant joignables, les sondes répondent « erreur » au lieu de planter."""
    broken = AsyncMock()
    broken.run.side_effect = OSError("connexion refusée")
    monkeypatch.setattr(main, "get_executor", lambda: broken)
    assert (await main.check_postgres()).startswith("erreur")

    real_client = httpx.AsyncClient

    def fake_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(lambda request: httpx.Response(503))
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", fake_client)
    assert await main.check_qdrant() == "HTTP 503"


async def test_postgres_probe_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    executor = AsyncMock()
    executor.run.return_value = (["count"], [[2]])
    monkeypatch.setattr(main, "get_executor", lambda: executor)
    assert await main.check_postgres() == "ok"


async def test_schema_lists_the_whitelist(async_client: httpx.AsyncClient) -> None:
    data = (await async_client.get("/schema")).json()
    assert "fact_sales" in data
    assert "channel_id" in data["fact_sales"]
    assert "customer_key" in data["fact_sales"]  # identifiant pseudonymisé, jamais l'identifiant H&M


async def test_engine_unavailable_returns_503(monkeypatch: pytest.MonkeyPatch) -> None:
    """Si le moteur RAG ne se charge pas (Qdrant arrêté...), l'API répond 503 au lieu de planter."""
    monkeypatch.setattr(main.state, "get_service", AsyncMock(side_effect=RuntimeError("Qdrant arrêté")))
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(STREAM_URL, json={"prompt": "Question valide"})
    assert response.status_code == 503
    assert "Qdrant arrêté" in response.json()["detail"]


async def test_app_state_loads_the_engine_once(monkeypatch: pytest.MonkeyPatch, rag_engine: Any) -> None:
    """Le moteur lourd (bge-m3 + reranker) est chargé une seule fois, même avec plusieurs requêtes."""
    from app.services import rag_engine as rag_module

    loader = MagicMock(return_value=rag_engine)
    monkeypatch.setattr(rag_module.RAGEngine, "from_env", loader)
    state = main.AppState()
    first = await state.get_service()
    second = await state.get_service()
    assert first is second
    loader.assert_called_once_with(with_llm=True)


async def test_lifespan_preloads_and_survives_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = AsyncMock(side_effect=RuntimeError("modèle introuvable"))
    monkeypatch.setattr(main.state, "get_service", calls)
    monkeypatch.setenv("PRELOAD_RAG", "1")
    async with main.lifespan(main.app):
        pass  # l'API démarre quand même : l'erreur est journalisée
    calls.assert_awaited_once()
