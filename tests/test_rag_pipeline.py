"""Séance 6, niveau 1 de la pyramide : DTO Pydantic v2 et logique du RAG (RRF, rerank, contexte).

Tests rapides et isolés : aucun modèle chargé, aucun réseau (Qdrant, bge-m3, reranker et LLM simulés).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from pydantic import ValidationError

from app.routers.chat_v1 import ChatStreamRequest, normalize_score
from app.schemas import ChatRequest, SQLRequest
from app.services.rag_engine import (
    Candidate,
    OpenAICompatibleLLM,
    QuotaExceededError,
    load_llm,
    reciprocal_rank_fusion,
)


def cand(chunk_id: str) -> Candidate:
    return Candidate(
        chunk_id=chunk_id,
        doc_id="d",
        section="S",
        title="T",
        content=chunk_id,
        parent_id=chunk_id,
        parent_content=chunk_id,
        tokens=1,
    )


# --------------------------------------------------------------------------- #
# DTO Pydantic v2 (corps envoyé par le frontend)
# --------------------------------------------------------------------------- #
class TestChatStreamRequest:
    def test_valid_payload_gets_defaults(self) -> None:
        req = ChatStreamRequest(prompt="  Quel est le panier moyen ?  ")
        assert req.prompt == "Quel est le panier moyen ?"  # espaces retirés
        assert req.top_k == 5
        assert req.session_id
        assert req.mode == "auto"

    @pytest.mark.parametrize("prompt", ["", "   ", "ab", "?!?", "x" * 501])
    def test_invalid_prompt_is_rejected(self, prompt: str) -> None:
        with pytest.raises(ValidationError):
            ChatStreamRequest(prompt=prompt)

    @pytest.mark.parametrize("top_k", [1, 20])
    def test_top_k_bounds_are_accepted(self, top_k: int) -> None:
        assert ChatStreamRequest(prompt="Question valide", top_k=top_k).top_k == top_k

    @pytest.mark.parametrize("top_k", [0, 21, 50, -1])
    def test_top_k_out_of_bounds_is_rejected(self, top_k: int) -> None:
        with pytest.raises(ValidationError):
            ChatStreamRequest(prompt="Question valide", top_k=top_k)

    def test_unknown_field_and_mode_are_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ChatStreamRequest.model_validate({"prompt": "Question valide", "injection": "DROP TABLE"})
        with pytest.raises(ValidationError):
            ChatStreamRequest.model_validate({"prompt": "Question valide", "mode": "admin"})


class TestS4Schemas:
    def test_chat_request_rules(self) -> None:
        assert ChatRequest(question="Top couleurs ?").mode == "auto"
        with pytest.raises(ValidationError):
            ChatRequest(question="???")

    def test_sql_request_minimum_length(self) -> None:
        with pytest.raises(ValidationError):
            SQLRequest(sql="SEL")


@pytest.mark.parametrize(("raw", "expected"), [(0.5, 0.5), (0.0, 0.0), (5.0, 0.9933), (-5.0, 0.0067)])
def test_cross_encoder_score_is_brought_into_0_1(raw: float, expected: float) -> None:
    assert normalize_score(raw) == expected


# --------------------------------------------------------------------------- #
# Fusion RRF (k = 60) sur des listes ordonnées fixes
# --------------------------------------------------------------------------- #
class TestReciprocalRankFusion:
    def test_scores_follow_the_formula(self) -> None:
        dense = [cand("doc_1"), cand("doc_2"), cand("doc_3")]
        sparse = [cand("doc_1"), cand("doc_3"), cand("doc_4")]
        fused = {c.chunk_id: c.scores["rrf"] for c in reciprocal_rank_fusion([dense, sparse], k=60)}
        assert fused["doc_1"] == pytest.approx(2 / 61)  # 1er dans les deux listes
        assert fused["doc_3"] == pytest.approx(1 / 63 + 1 / 62)
        assert fused["doc_2"] == pytest.approx(1 / 62)
        assert fused["doc_4"] == pytest.approx(1 / 63)

    def test_order_rewards_agreement_between_dense_and_bm25(self) -> None:
        dense = [cand("doc_1"), cand("doc_2"), cand("doc_3")]
        sparse = [cand("doc_1"), cand("doc_3"), cand("doc_4")]
        order = [c.chunk_id for c in reciprocal_rank_fusion([dense, sparse], k=60)]
        assert order == ["doc_1", "doc_3", "doc_2", "doc_4"]

    def test_top_n_and_empty_lists(self) -> None:
        assert reciprocal_rank_fusion([[], []]) == []
        many = [cand(f"c{i}") for i in range(30)]
        assert len(reciprocal_rank_fusion([many, many], top_n=20)) == 20


# --------------------------------------------------------------------------- #
# Moteur RAG complet sur doublures (Qdrant, bge-m3 et reranker simulés)
# --------------------------------------------------------------------------- #
class TestRagEngineWithMocks:
    def test_retrieve_runs_every_step_without_loading_models(
        self, rag_engine: Any, mock_qdrant_client: MagicMock, mock_cross_encoder: MagicMock
    ) -> None:
        result = rag_engine.retrieve("Comment est défini le panier moyen ?")
        mock_qdrant_client.search.assert_called_once()
        assert mock_cross_encoder.predict.call_count == 1
        assert {"encode_ms", "dense_ms", "sparse_ms", "rrf_ms", "rerank_ms", "retrieval_ms"} <= set(result.timings)
        assert len(result.reranked) <= 3  # final_k

    def test_cross_encoder_reorders_the_fused_list(self, rag_engine: Any) -> None:
        result = rag_engine.retrieve("Comment est défini le panier moyen ?")
        assert result.dense[0].chunk_id == "regles_metier-s03-c00"  # Qdrant simulé le met 1er
        assert result.reranked[0].chunk_id == "glossaire_kpi-s01-c00"  # le reranker remonte le bon chunk
        scores = [c.scores["cross"] for c in result.reranked]
        assert scores == sorted(scores, reverse=True)

    def test_bm25_finds_an_exact_column_name(self, rag_engine: Any) -> None:
        result = rag_engine.retrieve("Que contient sales_channel_id ?")
        assert result.sparse[0].chunk_id == "dictionnaire_donnees-s09-row03"

    def test_contexts_are_parent_sections_without_duplicates(self, rag_engine: Any) -> None:
        result = rag_engine.retrieve("panier moyen prix")
        contexts = rag_engine.build_contexts(result.reranked)
        assert len(contexts) == len({c.parent_id for c in result.reranked})
        assert any("couple (client, jour)" in ctx for ctx in contexts)

    def test_empty_collection_gives_a_clear_error(self, rag_engine: Any, mock_qdrant_client: MagicMock) -> None:
        mock_qdrant_client.scroll.return_value = ([], None)
        with pytest.raises(RuntimeError, match="vide"):
            rag_engine.retrieve("panier")


# --------------------------------------------------------------------------- #
# Client LLM réel, mais serveur simulé (httpx.MockTransport) : aucun appel payant
# --------------------------------------------------------------------------- #
def _patch_httpx(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    real_client = httpx.AsyncClient

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


async def _collect(llm: OpenAICompatibleLLM) -> str:
    return "".join([part async for part in llm.stream([{"role": "user", "content": "q"}])])


async def test_llm_client_parses_the_openai_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    body = (
        'data: {"choices": [{"delta": {"content": "Bon"}}]}\n\n'
        'data: {"choices": [{"delta": {"content": "jour"}}]}\n\n'
        "data: [DONE]\n\n"
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    _patch_httpx(monkeypatch, handler)
    llm = OpenAICompatibleLLM("https://llm.invalid/v1", "cle-de-test", "modele-test")
    assert await _collect(llm) == "Bonjour"
    assert seen[0].url.path == "/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer cle-de-test"


@pytest.mark.parametrize(
    ("status", "headers", "error"),
    [(402, {}, RuntimeError), (500, {}, RuntimeError), (429, {"retry-after": "900"}, QuotaExceededError)],
)
async def test_llm_client_reports_provider_errors(
    monkeypatch: pytest.MonkeyPatch, status: int, headers: dict[str, str], error: type[Exception]
) -> None:
    _patch_httpx(monkeypatch, lambda request: httpx.Response(status, text="erreur", headers=headers))
    with pytest.raises(error):
        await _collect(OpenAICompatibleLLM("https://llm.invalid/v1", "k", "m"))


def test_load_llm_needs_a_key_and_a_known_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="inconnu"):
        load_llm("fournisseur-inconnu")
    with pytest.raises(RuntimeError, match="Clé absente"):
        load_llm("groq")  # la fixture _no_llm_keys a retiré GROQ_API_KEY
    monkeypatch.setenv("GROQ_API_KEY", "cle-de-test")
    assert isinstance(load_llm("groq", "modele-test"), OpenAICompatibleLLM)
