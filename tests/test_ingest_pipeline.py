"""Tests du pipeline d'indexation avec Qdrant en mémoire et l'embedder factice (hermétiques)."""

import uuid
from pathlib import Path

import pytest
from qdrant_client import AsyncQdrantClient

from rag_core.chunking import chunk_document, load_corpus
from rag_core.embeddings import HashEmbedder, load_embedder
from rag_core.qdrant_store import (
    CollectionMismatchError,
    build_filter,
    build_payload,
    ensure_collection,
    index_chunks,
    point_id,
    upsert_with_retry,
)

CORPUS_DIR = Path(__file__).resolve().parents[1] / "data" / "raw" / "corpus"
COLLECTION = "test_col"


@pytest.fixture(scope="module")
def chunks():
    documents, _ = load_corpus(CORPUS_DIR)
    return [c for d in documents for c in chunk_document(d)]


@pytest.fixture
def embedder():
    return HashEmbedder(dimension=64)


@pytest.fixture
async def client():
    qdrant = AsyncQdrantClient(":memory:")
    yield qdrant
    await qdrant.close()


async def test_all_chunks_are_indexed(client, chunks, embedder):
    await ensure_collection(client, COLLECTION, embedder.dimension, payload_indexes=False)
    inserted = await index_chunks(client, COLLECTION, chunks, embedder, batch_size=10)
    assert inserted == len(chunks)
    assert (await client.count(COLLECTION, exact=True)).count == len(chunks)


async def test_ingestion_is_idempotent(client, chunks, embedder):
    await ensure_collection(client, COLLECTION, embedder.dimension, payload_indexes=False)
    await index_chunks(client, COLLECTION, chunks, embedder)
    await index_chunks(client, COLLECTION, chunks, embedder)          # on relance
    assert (await client.count(COLLECTION, exact=True)).count == len(chunks)   # pas de doublons


async def test_payload_has_required_traceability_fields(client, chunks, embedder):
    await ensure_collection(client, COLLECTION, embedder.dimension, payload_indexes=False)
    await index_chunks(client, COLLECTION, chunks, embedder)
    points, _ = await client.scroll(COLLECTION, limit=5, with_payload=True)
    for point in points:
        payload = point.payload
        for key in ("doc_id", "source", "page", "chunk_id", "category", "content", "parent_content", "embedder"):
            assert payload.get(key) not in (None, ""), key
        assert isinstance(payload["page"], int)
        assert payload["embedder"] == embedder.name


async def test_filtered_search_returns_only_requested_category(client, chunks, embedder):
    await ensure_collection(client, COLLECTION, embedder.dimension, payload_indexes=False)
    await index_chunks(client, COLLECTION, chunks, embedder)
    vector = embedder.encode(["colonne couleur article"])[0]
    hits = await client.search(COLLECTION, query_vector=vector, limit=5,
                               query_filter=build_filter(category="dictionnaire"))
    assert len(hits) == 5
    assert {h.payload["category"] for h in hits} == {"dictionnaire"}


async def test_search_finds_exact_keyword_chunk(client, chunks, embedder):
    """Plomberie : une requête reprenant les mots d'une section la retrouve (vérifie l'indexation, pas le sens)."""
    await ensure_collection(client, COLLECTION, embedder.dimension, payload_indexes=False)
    await index_chunks(client, COLLECTION, chunks, embedder)
    vector = embedder.encode(["sell-through unités vendues stock de fin de période"])[0]
    hits = await client.search(COLLECTION, query_vector=vector, limit=3)
    assert any(h.payload["section"] == "Taux d'écoulement (sell-through)" for h in hits)


async def test_dimension_mismatch_is_detected_and_recreate_fixes_it(client):
    await ensure_collection(client, COLLECTION, 64, payload_indexes=False)
    with pytest.raises(CollectionMismatchError, match="--recreate"):
        await ensure_collection(client, COLLECTION, 128, payload_indexes=False)
    status = await ensure_collection(client, COLLECTION, 128, recreate=True, payload_indexes=False)
    assert status == "recréée"


async def test_existing_collection_is_reused(client):
    assert await ensure_collection(client, COLLECTION, 64, payload_indexes=False) == "créée"
    assert await ensure_collection(client, COLLECTION, 64, payload_indexes=False) == "existante"


async def test_upsert_retries_then_succeeds():
    class FlakyClient:
        calls = 0

        async def upsert(self, **kwargs):
            FlakyClient.calls += 1
            if FlakyClient.calls < 3:
                raise ConnectionError("réseau coupé")

    await upsert_with_retry(FlakyClient(), "c", [], retries=3, base_delay=0.0)
    assert FlakyClient.calls == 3


async def test_upsert_gives_up_after_retries():
    class DeadClient:
        calls = 0

        async def upsert(self, **kwargs):
            DeadClient.calls += 1
            raise ConnectionError("serveur absent")

    with pytest.raises(ConnectionError):
        await upsert_with_retry(DeadClient(), "c", [], retries=2, base_delay=0.0)
    assert DeadClient.calls == 2


def test_point_ids_are_valid_deterministic_uuids(chunks):
    ids = [point_id(c) for c in chunks]
    assert ids == [point_id(c) for c in chunks]
    assert len(set(ids)) == len(ids)
    assert all(uuid.UUID(i).version == 5 for i in ids)


def test_build_filter():
    assert build_filter() is None
    flt = build_filter(category="glossaire", doc_id="glossaire_kpi")
    assert len(flt.must) == 2


def test_payload_carries_embedder_name(chunks):
    assert build_payload(chunks[0], "mon-modele")["embedder"] == "mon-modele"


def test_hash_embedder_is_deterministic_normalized_and_lexical():
    emb = HashEmbedder(64)
    a, b = emb.encode(["panier moyen"])[0], emb.encode(["panier moyen"])[0]
    assert a == b
    assert abs(sum(x * x for x in a) - 1.0) < 1e-9
    close = sum(x * y for x, y in zip(a, emb.encode(["calcul du panier moyen"])[0]))
    far = sum(x * y for x, y in zip(a, emb.encode(["code postal haché"])[0]))
    assert close > far


def test_load_embedder_hash_spec():
    assert load_embedder("hash").dimension == 384
    assert load_embedder("hash:128").dimension == 128
