"""Tests de la route SSE de la séance 5 (/api/v1/chat/stream) : faux LLM, faux RAG, aucune base, aucun réseau."""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
os.environ["PRELOAD_RAG"] = "0"

from fakes_s4 import FailingLLM, ScriptedLLM

from app import main
from app.routers import chat_v1
from app.services.text_to_sql import CopilotService, make_rag_retrieve

GOOD_SQL = (
    "```sql\nSELECT colour_group_name, count(*) AS units FROM fact_sales JOIN dim_article "
    "USING (article_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 2\n```"
)

CHUNKS = [
    {
        "chunk_id": "glossaire_kpi-s01-c00",
        "doc_id": "glossaire_kpi",
        "section": "Panier moyen (proxy)",
        "parent_id": "glossaire_kpi-s01",
        "content": "Panier = couple (client, jour).",
        "scores": {"cross": 0.91},
    },
    {
        "chunk_id": "glossaire_kpi-s01-c01",
        "doc_id": "glossaire_kpi",
        "section": "Panier moyen (proxy)",
        "parent_id": "glossaire_kpi-s01",
        "content": "Pas de numéro de commande.",
        "scores": {"cross": 0.62},
    },
    {
        "chunk_id": "regles_metier-s03-c00",
        "doc_id": "regles_metier",
        "section": "Prix normalisés",
        "parent_id": "regles_metier-s03",
        "content": "Les prix sont des indices.",
        "scores": {"cross": 0.40},
    },
]
CONTEXTS = [
    "## Panier moyen (proxy)\n\nPanier = couple (client, jour). Pas de numéro de commande.",
    "## Prix normalisés\n\nLes prix sont des indices.",
]


async def retrieve_two(question: str) -> dict:
    return {"chunks": CHUNKS, "contexts": CONTEXTS, "timings": {"retrieval_ms": 12.0}}


async def collect(gen) -> list[dict]:
    return [e async for e in gen]


@pytest.fixture(autouse=True)
def no_calibration(monkeypatch):
    """Ces tests vérifient les scores bruts : on ignore un éventuel data/confidence_calibration.json local."""
    monkeypatch.setattr(chat_v1, "load_calibration", lambda: None)


def parse_sse(body: str) -> list[dict]:
    return [json.loads(line[5:].strip()) for line in body.splitlines() if line.startswith("data:")]


# --- Fonctions pures --------------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "expected"),
    [(0.91, 0.91), (0, 0.0), (1, 1.0), (None, None), ("abc", None), (float("nan"), None), (0.0001, 0.0001)],
)
def test_normalize_score_keeps_probabilities(raw, expected):
    assert chat_v1.normalize_score(raw) == expected


def test_normalize_score_applies_sigmoid_to_logits():
    assert chat_v1.normalize_score(0.0) == 0.0  # déjà dans [0, 1] : inchangé
    assert chat_v1.normalize_score(3.0) == pytest.approx(0.9526, abs=1e-4)
    assert chat_v1.normalize_score(-3.0) == pytest.approx(0.0474, abs=1e-4)


def test_citations_follow_extract_numbering_with_parent_id():
    cits = chat_v1.build_citations(CHUNKS, CONTEXTS)
    assert [c["index"] for c in cits] == [1, 2]
    assert cits[0]["chunk_id"] == "glossaire_kpi-s01-c00"  # meilleur chunk de la section 1
    assert cits[0]["score"] == 0.91
    assert cits[0]["content_snippet"] == CONTEXTS[0]  # extrait exact envoyé au LLM
    assert cits[1]["document_id"] == "regles_metier"
    assert cits[1]["metadata"]["score_kind"] == "cross-encoder"


def test_citations_without_parent_id_match_by_content():
    chunks = [{k: v for k, v in c.items() if k != "parent_id"} for c in CHUNKS]
    cits = chat_v1.build_citations(chunks, CONTEXTS)
    assert [c["chunk_id"] for c in cits] == ["glossaire_kpi-s01-c00", "regles_metier-s03-c00"]


def test_citations_fall_back_to_order_and_cosine():
    chunks = [{"chunk_id": "x", "doc_id": "d", "section": "S", "content": "rien", "scores": {"cosine": 0.7}}]
    cits = chat_v1.build_citations(chunks, ["texte sans rapport", "autre"])
    assert cits[0]["chunk_id"] == "x" and cits[0]["score"] == 0.7 and cits[0]["metadata"]["score_kind"] == "cosinus"
    assert cits[1]["chunk_id"] == "extrait-2" and cits[1]["score"] is None


def test_top_k_limits_citations_and_average_ignores_missing_scores():
    assert len(chat_v1.build_citations(CHUNKS, CONTEXTS, top_k=1)) == 1
    assert chat_v1.average_confidence([{"score": 0.9}, {"score": None}, {"score": 0.5}]) == 0.7
    assert chat_v1.average_confidence([{"score": None}]) is None


def test_make_rag_retrieve_sends_parent_id():
    cand = SimpleNamespace(
        chunk_id="a-s01-c00", doc_id="a", section="S", parent_id="a-s01", content="c", scores={"cross": 0.5}
    )
    engine = SimpleNamespace(
        retrieve=lambda q: SimpleNamespace(reranked=[cand], timings={"rerank_ms": 1.0}),
        build_contexts=lambda chunks: ["ctx"],
    )
    import asyncio

    out = asyncio.run(make_rag_retrieve(engine)("q"))
    assert out["chunks"][0]["parent_id"] == "a-s01"


# --- Traduction du flux -----------------------------------------------------------
@pytest.mark.asyncio
async def test_doc_answer_sequence():
    service = CopilotService(
        retrieve_two, ScriptedLLM("AUCUNE_REQUETE", "Un panier est un couple client-jour [1]."), AsyncMock()
    )
    events = await collect(chat_v1.translate(service.stream("Panier moyen ?")))
    types = [e["type"] for e in events]
    assert types[0] == "status" and types[1] == "sources"
    assert types[-1] == "done" and "token" in types
    assert "".join(e["content"] for e in events if e["type"] == "token") == "Un panier est un couple client-jour [1]."
    done = events[-1]
    assert done["answer_kind"] == "doc"
    assert done["average_confidence"] == pytest.approx((0.91 + 0.40) / 2, abs=1e-4)
    assert done["total_latency_ms"] >= 0 and done["ttft_ms"] is not None


@pytest.mark.asyncio
async def test_sql_answer_adds_sql_citation_first():
    executor = AsyncMock()
    executor.run.return_value = (["colour_group_name", "units"], [["Black", 120], ["White", 80]])
    service = CopilotService(retrieve_two, ScriptedLLM(GOOD_SQL, "Black est en tête avec 120 unités."), executor)
    events = await collect(chat_v1.translate(service.stream("Top couleurs ?")))
    types = [e["type"] for e in events]
    assert types.index("sql") < types.index("rows") < types.index("token")
    last_sources = [e for e in events if e["type"] == "sources"][-1]
    first = last_sources["citations"][0]
    assert first["chunk_id"] == "sql" and first["score"] is None
    assert first["metadata"]["rows"] == [["Black", 120], ["White", 80]]
    assert "LIMIT" in first["content_snippet"].upper()
    assert events[-1]["answer_kind"] == "sql"


@pytest.mark.asyncio
async def test_llm_error_becomes_error_packet():
    service = CopilotService(retrieve_two, FailingLLM(), AsyncMock())
    events = await collect(chat_v1.translate(service.stream("Top couleurs ?")))
    assert events[-1] == {"type": "error", "stage": "llm", "message": "LLM indisponible : Erreur LLM 429 : quota"}


# --- Route HTTP ---------------------------------------------------------------------
@pytest.fixture
def client_factory():
    def make(*llm_replies):
        service = CopilotService(retrieve_two, ScriptedLLM(*llm_replies), AsyncMock())
        main.app.dependency_overrides[chat_v1.get_copilot_service] = lambda: service
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test")

    yield make
    main.app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_route_streams_prof_format(client_factory):
    async with client_factory("AUCUNE_REQUETE", "Réponse [1].") as client:
        resp = await client.post(
            "/api/v1/chat/stream", json={"prompt": "Panier moyen ?", "session_id": "s1", "top_k": 5}
        )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    packets = parse_sse(resp.text)
    assert {p["type"] for p in packets} >= {"status", "sources", "token", "done"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [{"prompt": "?!"}, {"prompt": "ok"}, {"question": "ancien format"}, {"prompt": "Panier moyen ?", "top_k": 0}],
)
async def test_route_rejects_bad_bodies(client_factory, body):
    async with client_factory() as client:
        resp = await client.post("/api/v1/chat/stream", json=body)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_cors_preflight_allows_frontend(client_factory):
    async with client_factory() as client:
        resp = await client.options(
            "/api/v1/chat/stream",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == "http://localhost:3000"


# --- Chronométrage des appels LLM ---------------------------------------------------
class WaitingLLM(ScriptedLLM):
    """Faux client qui « a attendu » 3 s de quota (429) à chaque appel, comme OpenAICompatibleLLM.waited_s."""

    async def stream(self, messages):
        self.waited_s = 3.0
        async for part in super().stream(messages):
            yield part


@pytest.mark.asyncio
async def test_tracking_reports_sql_llm_time_and_quota_wait():
    executor = AsyncMock()
    executor.run.return_value = (["colour_group_name", "units"], [["Black", 120]])
    base = CopilotService(retrieve_two, WaitingLLM(GOOD_SQL, "Black est en tête."), executor)
    run, tracked = chat_v1.with_tracking(base)
    assert run is not base and run.llm is tracked and base.llm is not tracked  # service partagé intact
    events = await collect(chat_v1.translate(run.stream("Top couleurs ?"), 5, tracked))
    timings = events[-1]["timings"]
    assert timings["llm_calls"] == 2 and timings["sql_llm_calls"] == 1
    assert timings["llm_quota_wait_ms"] == 6000.0
    assert timings["sql_llm_ms"] >= 0 and "answer_first_chunk_ms" in timings


def test_llm_timings_doc_answer_and_empty():
    calls = [
        {"duration_ms": 900.0, "first_chunk_ms": 850.0, "quota_wait_ms": 0.0},
        {"duration_ms": 400.0, "first_chunk_ms": 300.0, "quota_wait_ms": 0.0},
    ]
    out = chat_v1.llm_timings(calls, "doc")
    assert out["sql_llm_ms"] == 900.0 and out["answer_first_chunk_ms"] == 300.0
    assert chat_v1.llm_timings([], "doc") == {}
