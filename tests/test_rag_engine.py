"""Tests hors ligne du moteur RAG hybride et du golden dataset (aucun modèle, aucun réseau)."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "src"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from app.services.rag_engine import (  # noqa: E402
    NO_ANSWER,
    BM25Index,
    Candidate,
    OverlapReranker,
    RAGEngine,
    first_relevant_rank,
    load_golden,
    parse_sse_line,
    reciprocal_rank_fusion,
    tokenize,
)
from rag_core.chunking import chunk_document, load_corpus  # noqa: E402
from rag_core.embeddings import HashEmbedder  # noqa: E402
from rag_core.qdrant_store import build_points  # noqa: E402

CORPUS_DIR = ROOT / "data" / "raw" / "corpus"
GOLDEN = ROOT / "data" / "benchmark_golden.json"


def cand(chunk_id: str, **kw) -> Candidate:
    return Candidate(chunk_id=chunk_id, doc_id="d", section=kw.get("section", "S"), title="T",
                     content=kw.get("content", chunk_id), parent_id=kw.get("parent", chunk_id),
                     parent_content=kw.get("parent_content", f"## S\n\n{chunk_id}"), tokens=3)


@pytest.fixture(scope="module")
def hybrid_chunks():
    documents, _ = load_corpus(CORPUS_DIR)
    return [c for d in documents for c in chunk_document(d, "hybrid", 128, 1024, 16)]


# ----------------------------------------------------------------------------- golden
def test_golden_dataset_is_complete_and_points_to_real_chunks(hybrid_chunks):
    items = load_golden(GOLDEN)
    assert len(items) >= 15
    ids = [i["id"] for i in items]
    assert len(ids) == len(set(ids))
    existing = {c.chunk_id for c in hybrid_chunks}
    for item in items:
        assert item["question"].strip() and item["ground_truth"].strip(), item["id"]
        assert item["type"] in {"factuel", "piege_lexical", "hors_corpus"}
        if item["type"] == "hors_corpus":
            assert item["ground_truth_contexts"] == [] and item["ground_truth"] == NO_ANSWER
        else:
            assert item["ground_truth_contexts"], item["id"]
            missing = set(item["ground_truth_contexts"]) - existing
            assert not missing, f"{item['id']} : chunk_id introuvables en chunking hybride : {missing}"
    assert sum(i["type"] == "piege_lexical" for i in items) >= 3   # consigne : 3 requêtes pièges


def test_golden_traps_name_an_identifier_present_in_their_reference_chunk(hybrid_chunks):
    by_id = {c.chunk_id: c.content for c in hybrid_chunks}
    for item in load_golden(GOLDEN):
        if item["type"] != "piege_lexical":
            continue
        words = [w.strip("?«» ") for w in item["question"].split() if "_" in w or w.isupper()]
        assert words, item["id"]
        text = " ".join(by_id[c] for c in item["ground_truth_contexts"])
        assert any(w.split("=")[0] in text for w in words), item["id"]


# ----------------------------------------------------------------------------- briques
def test_tokenize_keeps_identifiers_whole_and_split_without_accents():
    tokens = tokenize("La colonne colour_group_name est utilisée pour les Tendances")
    assert "colour_group_name" in tokens and {"colour", "group", "name"} <= set(tokens)
    assert "utilisee" in tokens and "tendance" in tokens      # accents et pluriel retirés
    assert "la" not in tokens and "les" not in tokens


def test_bm25_ranks_exact_identifier_first():
    docs = ["colonne colour_group_name : groupe de couleur",
            "colonne colour_group_code : code du groupe de couleur",
            "chiffre d'affaires et prix moyen"]
    scores = BM25Index(docs).scores("à quoi sert colour_group_name ?")
    assert scores.index(max(scores)) == 0 and scores[2] == 0


def test_rrf_favours_documents_found_by_both_methods():
    dense = [cand("a"), cand("b"), cand("c")]
    sparse = [cand("c"), cand("d")]
    fused = reciprocal_rank_fusion([dense, sparse], k=60, top_n=10)
    assert fused[0].chunk_id == "c"                            # 1/63 + 1/61 > 1/61
    assert fused[0].scores["rrf"] == pytest.approx(1 / 63 + 1 / 61)
    assert {c.chunk_id for c in fused} == {"a", "b", "c", "d"}


def test_first_relevant_rank():
    chunks = [cand("x"), cand("y"), cand("z")]
    assert first_relevant_rank(chunks, ["z"]) == 3
    assert first_relevant_rank(chunks, ["absent"]) is None


def test_parse_sse_line():
    assert parse_sse_line('data: {"choices":[{"delta":{"content":"Bon"}}]}') == "Bon"
    assert parse_sse_line("data: [DONE]") is None
    assert parse_sse_line(": keep-alive") is None


# ----------------------------------------------------------------------------- moteur complet
class FakeLLM:
    name = "fake"

    def __init__(self):
        self.messages = None

    async def stream(self, messages):
        self.messages = messages
        for word in ["Réponse ", "de ", "test [1]."]:
            yield word


@pytest.fixture(scope="module")
def engine(hybrid_chunks):
    from qdrant_client import QdrantClient, models

    embedder = HashEmbedder(384)
    client = QdrantClient(":memory:")
    client.create_collection("t", vectors_config=models.VectorParams(size=384, distance=models.Distance.COSINE))
    from rag_core.chunking import embedding_text
    vectors = embedder.encode([embedding_text(c) for c in hybrid_chunks])
    client.upsert("t", points=build_points(hybrid_chunks, vectors, embedder.name))
    return RAGEngine(client, "t", embedder, OverlapReranker(), FakeLLM())


def test_retrieve_runs_every_step_and_times_it(engine):
    res = engine.retrieve("Que contient la colonne sales_channel_id ?")
    assert len(res.dense) == 20 and len(res.fused) <= 20 and len(res.reranked) == 5
    assert res.sparse[0].chunk_id == "dictionnaire_donnees-s09-row03"     # BM25 : identifiant exact (ancienne colonne CSV)
    for key in ("encode_ms", "dense_ms", "sparse_ms", "rrf_ms", "rerank_ms", "retrieval_ms"):
        assert res.timings[key] >= 0
    assert all("cross" in c.scores for c in res.reranked)


def test_contexts_are_deduplicated_parents_within_budget(engine):
    res = engine.retrieve("colonnes de la table articles")
    contexts = engine.build_contexts(res.reranked)
    assert len(contexts) == len(set(contexts)) <= 5
    assert all(c.startswith("## ") for c in contexts)
    engine.max_context_tokens, saved = 50, engine.max_context_tokens
    try:
        small = engine.build_contexts(res.reranked)
        assert sum(len(c.split()) for c in small) < sum(len(c.split()) for c in contexts)
    finally:
        engine.max_context_tokens = saved


def test_query_rag_streams_retrieval_tokens_then_done(engine):
    async def collect():
        return [e async for e in engine.query_rag("Comment calculer le panier moyen ?")]
    events = asyncio.run(collect())
    assert events[0]["type"] == "retrieval" and events[-1]["type"] == "done"
    assert [e["text"] for e in events if e["type"] == "token"] == ["Réponse ", "de ", "test [1]."]
    done = events[-1]
    assert done["answer"] == "Réponse de test [1]."
    assert {"ttft_ms", "first_token_e2e_ms", "total_ms"} <= done["timings"].keys()
    prompt = engine.llm.messages
    assert NO_ANSWER in prompt[0]["content"] and "[1]" in prompt[1]["content"]


def test_fill_fiche_writes_non_mesure_without_results(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import fill_fiche
    text = fill_fiche.render("RetailBI-Copilot", "A, B", None, None)
    assert "non mesuré" in text and "RetailBI-Copilot" in text
    assert "0.9" not in text                                   # aucune valeur inventée


def test_evaluate_ragas_saves_after_each_answer_and_resumes(engine, tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import evaluate_ragas as ev
    from app.services.rag_engine import QuotaExceededError

    items = load_golden(GOLDEN)[:3]
    path = tmp_path / "answers.json"
    rows = asyncio.run(ev.generate_answers(engine, items, 0, path, []))
    assert [r["id"] for r in rows] == [i["id"] for i in items]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert len(saved) == 3 and all(r["prompt_version"] == ev.PROMPT_VERSION for r in saved)

    class QuotaLLM:
        name = "quota"

        async def stream(self, messages):
            raise QuotaExceededError("quota")
            yield ""   # pragma: no cover

    saved_llm, engine.llm = engine.llm, QuotaLLM()
    try:
        # tout est déjà fait : aucune requête au LLM
        assert len(asyncio.run(ev.generate_answers(engine, items, 0, path, saved))) == 3
        # une question de plus : quota -> arrêt propre, les 3 réponses restent sauvegardées
        with pytest.raises(SystemExit):
            asyncio.run(ev.generate_answers(engine, load_golden(GOLDEN)[:4], 0, path, saved))
        assert len(json.loads(path.read_text(encoding="utf-8"))) == 3
    finally:
        engine.llm = saved_llm
