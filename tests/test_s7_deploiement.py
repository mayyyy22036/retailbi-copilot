"""Séance 7 : ce que la conteneurisation ajoute au code (tout est hors ligne, aucun vrai modèle ni réseau).

- TeiEmbedder / TeiReranker : clients HTTP de Text Embeddings Inference (bge-m3 et bge-reranker-base servis
  dans leurs propres conteneurs), testés avec httpx.MockTransport ;
- load_embedder / load_reranker : choix du client selon EMBEDDING_SERVICE_URL / RERANKER_SERVICE_URL ;
- /ready : sonde de disponibilité (503 tant que PostgreSQL, Qdrant et le moteur RAG ne sont pas prêts).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest

from app import main
from app.services import rag_engine
from rag_core import embeddings


def _transport(handler: Any, seen: list[dict[str, Any]]) -> httpx.MockTransport:
    def wrapped(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"path": request.url.path, "body": body})
        return handler(body)

    return httpx.MockTransport(wrapped)


# --------------------------------------------------------------------------- #
# Clients TEI
# --------------------------------------------------------------------------- #
def test_tei_embedder_batches_and_keeps_order() -> None:
    seen: list[dict[str, Any]] = []
    transport = _transport(
        lambda body: httpx.Response(200, json=[[float(len(t)), 0.0, 1.0] for t in body["inputs"]]), seen
    )
    embedder = embeddings.TeiEmbedder("http://embedder:80/", batch_size=2, transport=transport)

    vectors = embedder.encode(["a", "bb", "ccc"])

    assert vectors == [[1.0, 0.0, 1.0], [2.0, 0.0, 1.0], [3.0, 0.0, 1.0]]
    assert [len(s["body"]["inputs"]) for s in seen] == [2, 1]  # découpage en lots
    assert all(s["path"] == "/embed" and s["body"]["normalize"] and s["body"]["truncate"] for s in seen)
    assert embedder.dimension == 3  # déduite de la réponse, sans requête supplémentaire
    assert len(seen) == 2


def test_tei_embedder_dimension_probe() -> None:
    seen: list[dict[str, Any]] = []
    transport = _transport(lambda body: httpx.Response(200, json=[[0.0] * 1024]), seen)
    assert embeddings.TeiEmbedder("http://embedder", transport=transport).dimension == 1024


def test_tei_embedder_raises_on_http_error() -> None:
    transport = _transport(lambda body: httpx.Response(413, json={"error": "batch trop grand"}), [])
    with pytest.raises(httpx.HTTPStatusError):
        embeddings.TeiEmbedder("http://embedder", transport=transport).encode(["x"])


def test_tei_reranker_restores_original_order() -> None:
    def handler(body: dict[str, Any]) -> httpx.Response:
        scored = [{"index": i, "score": 0.1 * (i + 1)} for i in range(len(body["texts"]))]
        return httpx.Response(200, json=sorted(scored, key=lambda x: -x["score"]))  # TEI trie par score

    seen: list[dict[str, Any]] = []
    reranker = rag_engine.TeiReranker("http://reranker", transport=_transport(handler, seen))
    scores = reranker.predict([("q", "p0"), ("q", "p1"), ("q", "p2")])

    assert scores == pytest.approx([0.1, 0.2, 0.3])
    assert seen[0]["path"] == "/rerank"
    assert seen[0]["body"] == {"query": "q", "texts": ["p0", "p1", "p2"], "raw_scores": False, "truncate": True}
    assert "TEI" in reranker.name


def test_tei_reranker_groups_queries_and_batches_of_32() -> None:
    seen: list[dict[str, Any]] = []
    handler = lambda body: httpx.Response(200, json=[{"index": i, "score": 0.5} for i in range(len(body["texts"]))])  # noqa: E731
    reranker = rag_engine.TeiReranker("http://reranker", transport=_transport(handler, seen))
    pairs = [("q1", f"p{i}") for i in range(40)] + [("q2", "autre")]

    assert reranker.predict(pairs) == [0.5] * 41
    assert [(s["body"]["query"], len(s["body"]["texts"])) for s in seen] == [("q1", 32), ("q1", 8), ("q2", 1)]


def test_loaders_pick_tei_when_service_url_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEDDING_SERVICE_URL", "http://embedder:80")
    monkeypatch.setenv("RERANKER_SERVICE_URL", "http://reranker:80")
    assert isinstance(embeddings.load_embedder("BAAI/bge-m3"), embeddings.TeiEmbedder)
    assert isinstance(rag_engine.load_reranker("BAAI/bge-reranker-base"), rag_engine.TeiReranker)
    # les doublures de test restent prioritaires
    assert isinstance(embeddings.load_embedder("hash:64"), embeddings.HashEmbedder)
    assert isinstance(rag_engine.load_reranker("overlap"), rag_engine.OverlapReranker)


# --------------------------------------------------------------------------- #
# Sonde /ready
# --------------------------------------------------------------------------- #
@pytest.fixture
def fresh_state(monkeypatch: pytest.MonkeyPatch) -> main.AppState:
    state = main.AppState()
    monkeypatch.setattr(main, "state", state)
    return state


async def test_ready_is_503_until_engine_loaded(
    async_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, fresh_state: main.AppState
) -> None:
    monkeypatch.setattr(main, "check_postgres", AsyncMock(return_value="ok"))
    monkeypatch.setattr(main, "check_qdrant", AsyncMock(return_value="ok"))
    go, loaded = asyncio.Event(), asyncio.Event()

    async def fake_get_service() -> Any:
        await go.wait()  # chargement « lent » des modèles
        fresh_state.service = object()  # type: ignore[assignment]
        loaded.set()
        return fresh_state.service

    monkeypatch.setattr(fresh_state, "get_service", fake_get_service)

    first = await async_client.get("/ready")
    assert first.status_code == 503  # moteur pas encore chargé : chargement lancé en tâche de fond
    go.set()
    await asyncio.wait_for(loaded.wait(), 1)

    second = await async_client.get("/ready")
    assert second.status_code == 200
    assert second.json()["rag_loaded"] is True


async def test_ready_is_503_when_a_dependency_is_down(
    async_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, fresh_state: main.AppState
) -> None:
    fresh_state.service = object()  # type: ignore[assignment]
    monkeypatch.setattr(main, "check_postgres", AsyncMock(return_value="erreur : OSError"))
    monkeypatch.setattr(main, "check_qdrant", AsyncMock(return_value="ok"))
    response = await async_client.get("/ready")
    assert response.status_code == 503
    assert response.json()["status"] == "degraded"


async def test_ready_does_not_start_a_second_load(
    async_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, fresh_state: main.AppState
) -> None:
    monkeypatch.setattr(main, "check_postgres", AsyncMock(return_value="ok"))
    monkeypatch.setattr(main, "check_qdrant", AsyncMock(return_value="ok"))
    release = asyncio.Event()
    calls = 0

    async def slow_get_service() -> Any:
        nonlocal calls
        calls += 1
        await release.wait()
        raise RuntimeError("Qdrant vide")

    monkeypatch.setattr(fresh_state, "get_service", slow_get_service)
    assert (await async_client.get("/ready")).status_code == 503
    assert (await async_client.get("/ready")).status_code == 503
    await asyncio.sleep(0)
    assert calls == 1  # un seul chargement en cours à la fois
    release.set()
    await asyncio.sleep(0.01)
    assert fresh_state.warmup is not None and fresh_state.warmup.done()


# --------------------------------------------------------------------------- #
# k8s/make_secret.py : Secret Kubernetes généré depuis le .env
# --------------------------------------------------------------------------- #
def _make_secret_module() -> Any:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "k8s" / "make_secret.py"
    spec = importlib.util.spec_from_file_location("make_secret", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_make_secret_strips_inline_comments(tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "# commentaire\nPOSTGRES_USER=appuser\nPOSTGRES_PASSWORD='p@ss #1'\nPOSTGRES_DB=fashionbi\n"
        "POSTGRES_READONLY_PASSWORD=lecture\nLLM_PROVIDER=groq          # groq | mistral\n",
        encoding="utf-8",
    )
    make_secret = _make_secret_module()
    assert make_secret.main(["--env-file", str(env)]) == 0
    secret = json.loads(capsys.readouterr().out)
    assert secret["kind"] == "Secret" and secret["metadata"]["namespace"] == "retailbi"
    assert secret["stringData"]["LLM_PROVIDER"] == "groq"  # kubectl --from-env-file aurait gardé le commentaire
    assert secret["stringData"]["POSTGRES_PASSWORD"] == "p@ss #1"


def test_make_secret_refuses_missing_required_keys(tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    env = tmp_path / ".env"
    env.write_text("POSTGRES_USER=appuser\n", encoding="utf-8")
    assert _make_secret_module().main(["--env-file", str(env), "--check"]) == 1
    assert "POSTGRES_PASSWORD" in capsys.readouterr().err


async def test_cors_allows_session_header_for_ingress_affinity(async_client: httpx.AsyncClient) -> None:
    """Le navigateur envoie X-Session-Id (hachage de l'Ingress) : le pré-vol CORS doit l'accepter."""
    response = await async_client.options(
        "/api/v1/chat/stream",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-session-id",
        },
    )
    assert response.status_code == 200
    assert "x-session-id" in response.headers["access-control-allow-headers"].lower()
