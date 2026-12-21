"""US-10 : cache sémantique (Redis simulé, aucun réseau, aucun modèle d'embedding)."""

from __future__ import annotations

import builtins

import pytest

from app.services.semantic_cache import (
    CacheConfig,
    MemoEmbedder,
    MemoryBackend,
    RedisBackend,
    SemanticCache,
    cosine,
    normalize_question,
    pack_vector,
    question_signature,
    unpack_vector,
)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def fake_embed(table: dict[str, list[float]]):  # type: ignore[no-untyped-def]
    """Embedder simulé : vecteur écrit à l'avance pour chaque question."""

    def embed(question: str) -> list[float]:
        return table[question]

    return embed


def make_cache(embed=None, clock=None, **config):  # type: ignore[no-untyped-def]
    clock = clock or Clock()
    return SemanticCache(MemoryBackend(clock=clock), CacheConfig(**config), embed, data_fingerprint="t", clock=clock)


# --------------------------------------------------------------------------- #
# Normalisation et signature (garde-fou BI)
# --------------------------------------------------------------------------- #
def test_normalize_removes_case_accents_and_punctuation() -> None:
    assert normalize_question("  Quel est le CA, en Août 2020 ?! ") == "quel est le ca en aout 2020"


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Quel est le CA de septembre 2020 ?", "Donne-moi le chiffre d'affaires de Septembre 2020"),
        ("Top 5 des couleurs les plus vendues", "Les 5 couleurs les plus vendues ?"),
        ("Ventes de Menswear en 2019", "ventes menswear 2019"),
        ("Quel est le panier moyen ?", "C'est combien, le panier moyen ?"),
    ],
)
def test_paraphrases_share_the_same_signature(a: str, b: str) -> None:
    assert question_signature(a) == question_signature(b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Quel est le CA de septembre 2020 ?", "Quel est le CA d'août 2020 ?"),  # autre mois
        ("Top 5 des couleurs les plus vendues", "Top 10 des couleurs les plus vendues"),  # autre N
        ("Quelles couleurs se vendent le plus ?", "Quelles couleurs se vendent le moins ?"),  # sens inverse
        ("CA par couleur en 2019", "CA par catégorie en 2019"),  # autre axe
        ("CA par couleur en 2019", "Unités vendues par couleur en 2019"),  # autre mesure
        ("Ventes de Menswear en 2019", "Ventes de Ladieswear en 2019"),  # autre valeur
        ("CA d'hier", "CA de la semaine dernière"),  # autre période relative
        ("Ventes des articles noirs", "Ventes des articles hors noirs"),  # négation
        ("CA du jour le plus fort", "CA du mois le plus fort"),  # autre granularité
    ],
)
def test_bi_traps_have_different_signatures(a: str, b: str) -> None:
    assert question_signature(a) != question_signature(b)


def test_vector_packing_roundtrip() -> None:
    vec = [0.1, -0.5, 0.25]
    assert unpack_vector(pack_vector(vec)) == pytest.approx(vec, rel=1e-6)
    assert cosine(vec, vec) == pytest.approx(1.0)
    assert cosine([1.0, 0.0], [0.0]) == -1.0


# --------------------------------------------------------------------------- #
# Recherche exacte et sémantique
# --------------------------------------------------------------------------- #
async def test_exact_hit_needs_no_embedding() -> None:
    cache = make_cache(embed=None)
    assert await cache.store("Quel est le CA ?", "auto", {"answer": "42"}, None)
    lookup = await cache.lookup("quel est le ca", "auto")
    assert lookup.hit is not None and lookup.hit.kind == "exact"
    assert lookup.hit.entry["answer"] == "42"
    assert lookup.embed_ms == 0.0
    assert (await cache.lookup("Quel est le CA ?", "sql")).hit is None  # autre mode = autre réponse possible


async def test_semantic_hit_above_threshold_and_miss_below() -> None:
    vectors = {
        "Quel est le panier moyen ?": [1.0, 0.0, 0.0],
        "Donne le panier moyen": [0.99, 0.1, 0.0],  # cosinus 0,995
        "Panier moyen stp": [0.8, 0.6, 0.0],  # cosinus 0,80
    }
    cache = make_cache(embed=fake_embed(vectors))
    await cache.store("Quel est le panier moyen ?", "auto", {"answer": "A"}, None)
    hit = await cache.lookup("Donne le panier moyen", "auto")
    assert hit.hit is not None and hit.hit.kind == "semantic"
    assert hit.hit.similarity == pytest.approx(0.995, abs=1e-3)
    assert hit.hit.info()["matched_question"] == "Quel est le panier moyen ?"
    miss = await cache.lookup("Panier moyen stp", "auto")
    assert miss.hit is None and miss.best_similarity == pytest.approx(0.8, abs=1e-3)
    assert miss.vector is not None  # réutilisé pour l'écriture : pas de second encodage
    assert cache.stats.as_dict()["hits_semantic"] == 1 and cache.stats.misses == 1


async def test_signature_guard_blocks_identical_vectors_with_other_month() -> None:
    same = [1.0, 0.0]
    cache = make_cache(embed=fake_embed({"CA de septembre 2020": same, "CA d'août 2020": same}))
    await cache.store("CA de septembre 2020", "auto", {"answer": "sept"}, None)
    lookup = await cache.lookup("CA d'août 2020", "auto")
    assert lookup.hit is None  # cosinus = 1, mais la période diffère : jamais la réponse de septembre


async def test_threshold_is_configurable() -> None:
    vectors = {"q1 panier": [1.0, 0.0], "q2 panier": [0.8, 0.6]}
    cache = make_cache(embed=fake_embed(vectors), threshold=0.75)
    await cache.store("q1 panier", "auto", {"answer": "x"}, None)
    assert (await cache.lookup("q2 panier", "auto")).hit is not None


# --------------------------------------------------------------------------- #
# Invalidation
# --------------------------------------------------------------------------- #
async def test_ttl_expires_entries() -> None:
    clock = Clock()
    cache = make_cache(clock=clock, ttl_s=60)
    await cache.store("Quel est le CA ?", "auto", {"answer": "1"}, None)
    clock.now += 61
    assert (await cache.lookup("Quel est le CA ?", "auto")).hit is None


async def test_invalidate_hides_every_entry() -> None:
    cache = make_cache()
    await cache.store("Quel est le CA ?", "auto", {"answer": "1"}, None)
    assert await cache.invalidate() == 1
    assert (await cache.lookup("Quel est le CA ?", "auto")).hit is None


async def test_version_and_data_fingerprint_change_the_namespace() -> None:
    clock = Clock()
    backend = MemoryBackend(clock=clock)
    v1 = SemanticCache(backend, CacheConfig(version="v1"), None, data_fingerprint="20200922-100", clock=clock)
    await v1.store("Quel est le CA ?", "auto", {"answer": "1"}, None)
    v2 = SemanticCache(backend, CacheConfig(version="v2"), None, data_fingerprint="20200922-100", clock=clock)
    reloaded = SemanticCache(backend, CacheConfig(version="v1"), None, data_fingerprint="20200922-200", clock=clock)
    assert (await v2.lookup("Quel est le CA ?", "auto")).hit is None
    assert (await reloaded.lookup("Quel est le CA ?", "auto")).hit is None


async def test_disabled_cache_never_answers() -> None:
    cache = make_cache(enabled=False)
    assert not await cache.store("Quel est le CA ?", "auto", {"answer": "1"}, None)
    assert (await cache.lookup("Quel est le CA ?", "auto")).hit is None


# --------------------------------------------------------------------------- #
# Panne de Redis : disjoncteur, le chat continue sans cache
# --------------------------------------------------------------------------- #
class BrokenBackend(MemoryBackend):
    async def get(self, key: str) -> str | None:
        raise ConnectionError("Redis arrêté")


async def test_backend_failure_opens_the_breaker() -> None:
    clock = Clock()
    cache = SemanticCache(BrokenBackend(clock=clock), CacheConfig(), None, clock=clock)
    lookup = await cache.lookup("Quel est le CA ?", "auto")
    assert lookup.hit is None and lookup.reason == "erreur Redis"
    assert not cache.available and cache.stats.errors == 1
    clock.now += 31
    assert cache.available


# --------------------------------------------------------------------------- #
# RedisBackend : mêmes commandes, client redis simulé
# --------------------------------------------------------------------------- #
class FakeRedis:
    """Sous-ensemble de redis.asyncio.Redis utilisé par RedisBackend (decode_responses=True)."""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.ttl: dict[str, int | None] = {}

    async def get(self, key: str) -> str | None:
        return self.kv.get(key)

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.kv[key], self.ttl[key] = value, ex

    async def mget(self, keys: list[str]) -> list[str | None]:
        return [self.kv.get(k) for k in keys]

    async def sadd(self, key: str, *members: str) -> None:
        self.sets.setdefault(key, set()).update(members)

    async def expire(self, key: str, seconds: int) -> None:
        self.ttl[key] = seconds

    async def smembers(self, key: str) -> builtins.set[str]:
        return set(self.sets.get(key, set()))

    async def srem(self, key: str, *members: str) -> None:
        self.sets.get(key, set()).difference_update(members)

    async def incr(self, key: str) -> int:
        self.kv[key] = str(int(self.kv.get(key, "0")) + 1)
        return int(self.kv[key])

    async def ping(self) -> bool:
        return True


async def test_redis_backend_stores_with_ttl_and_finds_by_cosine() -> None:
    fake = FakeRedis()
    vectors = {"Quel est le panier moyen ?": [1.0, 0.0], "Donne le panier moyen": [0.99, 0.05]}
    cache = SemanticCache(RedisBackend(fake), CacheConfig(ttl_s=120), fake_embed(vectors), data_fingerprint="f")
    await cache.store("Quel est le panier moyen ?", "auto", {"answer": "A"}, None)
    assert set(fake.ttl.values()) == {120}  # entrée, index exact et seau sémantique expirent tous
    assert (await cache.lookup("Donne le panier moyen", "auto")).hit is not None
    described = await cache.describe()
    assert described["reachable"] is True and described["backend"] == "RedisBackend"


async def test_expired_entries_are_removed_from_the_bucket() -> None:
    fake = FakeRedis()
    vectors = {"Quel est le panier moyen ?": [1.0, 0.0], "Donne le panier moyen": [0.99, 0.05]}
    cache = SemanticCache(RedisBackend(fake), CacheConfig(), fake_embed(vectors), data_fingerprint="f")
    await cache.store("Quel est le panier moyen ?", "auto", {"answer": "A"}, None)
    for key in [k for k in fake.kv if ":e:" in k]:
        del fake.kv[key]  # Redis a expiré l'entrée, le seau la cite encore
    assert (await cache.lookup("Donne le panier moyen", "auto")).hit is None
    assert all(not members for members in fake.sets.values())


# --------------------------------------------------------------------------- #
# Embedder mémorisé : le RAG réutilise le vecteur calculé par le cache
# --------------------------------------------------------------------------- #
class CountingEmbedder:
    name = "compteur"

    def __init__(self) -> None:
        self.calls = 0

    def encode(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return [[3.0, 4.0] for _ in texts]


def test_memo_embedder_encodes_each_question_once() -> None:
    inner = CountingEmbedder()
    memo = MemoEmbedder(inner, size=2)
    assert memo.encode_one("Quel est le CA ?") == pytest.approx([0.6, 0.8])
    memo.encode(["Quel est le CA ?"])  # la recherche dense du RAG
    assert inner.calls == 1
    memo.encode(["a", "b"])  # lot : pas mémorisé
    assert inner.calls == 2
    assert memo.name == "compteur"


def test_calibration_pairs_agree_with_the_signature_guard() -> None:
    """data/cache_pairs.json (banc scripts/bench_cache.py) : chaque piège a une signature différente."""
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "data" / "cache_pairs.json"
    pairs = json.loads(path.read_text(encoding="utf-8"))["pairs"]
    wrong = [p for p in pairs if (question_signature(p["a"]) == question_signature(p["b"])) != p["same"]]
    assert len(pairs) >= 30 and not wrong
