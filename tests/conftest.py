"""Fixtures partagées de la séance 6 : backend 100 % simulé, aucun réseau, aucun vrai LLM.

Doublures utilisées (pyramide des tests, niveaux 1 et 2) :
    mock_qdrant_client  -> remplace le client Qdrant (search / scroll renvoient des points prédéfinis)
    mock_embedder       -> remplace bge-m3 (vecteur fixe, aucun poids chargé)
    mock_cross_encoder  -> remplace bge-reranker-base (score déterministe, aucun poids chargé)
    mock_llm            -> remplace Groq / Mistral (réponses écrites à l'avance, en morceaux comme un flux)
    mock_sql_executor   -> remplace la session PostgreSQL lecture seule (AsyncMock)
    rag_engine          -> le VRAI moteur RAG (BM25 + RRF + rerank) branché sur ces doublures
    async_client        -> httpx.AsyncClient relié à FastAPI par ASGITransport (aucun port ouvert)

Garde-fou : toute connexion réseau vers une adresse autre que la machine locale fait échouer le test,
et les clés d'API LLM sont retirées de l'environnement pendant chaque test.
"""

from __future__ import annotations

import os
import socket
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "src", ROOT / "tests"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

# Le moteur RAG (modèles lourds) ne doit jamais être chargé au démarrage de l'API pendant les tests.
os.environ["PRELOAD_RAG"] = "0"

LLM_KEY_VARS = ("GROQ_API_KEY", "MISTRAL_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY", "JUDGE_API_KEY")


# --------------------------------------------------------------------------- #
# Garde-fou réseau
# --------------------------------------------------------------------------- #
class NetworkBlockedError(RuntimeError):
    """Un test a tenté de sortir sur le réseau (LLM, Qdrant distant, Internet...)."""


_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "testserver", "test"}


def _is_local(address: Any) -> bool:
    if isinstance(address, str | bytes):  # socket Unix (Linux/macOS)
        return True
    host = str(address[0]) if isinstance(address, tuple) and address else ""
    return host in _LOCAL_HOSTS or host.startswith("127.")


_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_getaddrinfo = socket.getaddrinfo


def _guarded_connect(self: socket.socket, address: Any) -> None:
    if not _is_local(address):
        raise NetworkBlockedError(f"Connexion réseau interdite pendant les tests : {address!r}")
    _real_connect(self, address)


def _guarded_connect_ex(self: socket.socket, address: Any) -> int:
    if not _is_local(address):
        raise NetworkBlockedError(f"Connexion réseau interdite pendant les tests : {address!r}")
    return _real_connect_ex(self, address)


def _guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
    name = host.decode() if isinstance(host, bytes) else str(host)
    if not _is_local((name,)):
        raise NetworkBlockedError(f"Résolution DNS interdite pendant les tests : {name}")
    return _real_getaddrinfo(host, *args, **kwargs)


@pytest.fixture(autouse=True, scope="session")
def _block_network() -> Iterator[None]:
    """La machine locale reste permise : asyncio en a besoin sous Windows (socketpair sur 127.0.0.1)."""
    patches = {"connect": _guarded_connect, "connect_ex": _guarded_connect_ex}
    for name, func in patches.items():
        setattr(socket.socket, name, func)
    socket.getaddrinfo = _guarded_getaddrinfo
    try:
        yield
    finally:
        socket.socket.connect = _real_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = _real_connect_ex  # type: ignore[method-assign]
        socket.getaddrinfo = _real_getaddrinfo


@pytest.fixture(autouse=True)
def _no_llm_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Même si le .env local contient une clé Groq, aucun test ne peut l'utiliser."""
    for var in LLM_KEY_VARS:
        monkeypatch.delenv(var, raising=False)


# --------------------------------------------------------------------------- #
# Doublures du RAG
# --------------------------------------------------------------------------- #
@pytest.fixture
def mock_qdrant_points() -> list[dict[str, Any]]:
    """Trois chunks du corpus RetailBI (payload au format de l'ingestion hybride)."""
    return [
        {
            "chunk_id": "glossaire_kpi-s01-c00",
            "doc_id": "glossaire_kpi",
            "section": "Panier moyen (proxy)",
            "title": "Glossaire des KPI",
            "content": "Panier moyen = chiffre d'affaires / nombre de paniers. Un panier = couple (client, jour).",
            "parent_id": "glossaire_kpi-s01",
            "parent_content": "## Panier moyen (proxy)\n\nUn panier = couple (client, jour). Pas de numéro de commande.",
            "tokens": 20,
        },
        {
            "chunk_id": "dictionnaire_donnees-s09-row03",
            "doc_id": "dictionnaire_donnees",
            "section": "Table fact_sales",
            "title": "Dictionnaire de données",
            "content": "| sales_channel_id | entier | canal de vente 1 ou 2 (non documenté par H&M) |",
            "parent_id": "dictionnaire_donnees-s09",
            "parent_content": "## Table fact_sales\n\n| sales_channel_id | entier | canal 1 ou 2 |",
            "tokens": 18,
        },
        {
            "chunk_id": "regles_metier-s03-c00",
            "doc_id": "regles_metier",
            "section": "Prix normalisés",
            "title": "Règles métier",
            "content": "Les prix sont des indices normalisés, pas des euros.",
            "parent_id": "regles_metier-s03",
            "parent_content": "## Prix normalisés\n\nLes prix sont des indices normalisés, pas des euros.",
            "tokens": 12,
        },
    ]


@pytest.fixture
def mock_qdrant_client(mock_qdrant_points: list[dict[str, Any]]) -> MagicMock:
    """Client Qdrant simulé : ``search`` (dense) et ``scroll`` (corpus pour BM25), aucune connexion."""
    client = MagicMock(name="QdrantClient")
    hits = [SimpleNamespace(id=i, payload=p, score=round(0.9 - 0.1 * i, 2)) for i, p in enumerate(mock_qdrant_points)]
    # Ordre dense volontairement différent de l'ordre du reranker : le test vérifie que le rerank réordonne.
    client.search.return_value = list(reversed(hits))
    client.scroll.return_value = (hits, None)
    return client


@pytest.fixture
def mock_embedder() -> MagicMock:
    embedder = MagicMock(name="Embedder")
    embedder.name = "faux-embedder"
    embedder.dimension = 4
    embedder.encode.side_effect = lambda texts: [[0.5, 0.5, 0.5, 0.5] for _ in texts]
    return embedder


def fake_cross_encoder_scores(pairs: list[tuple[str, str]]) -> list[float]:
    """Score déterministe = part des mots de la question présents dans le passage (comme un reranker idéal)."""
    scores = []
    for query, passage in pairs:
        words = {w for w in query.lower().split() if len(w) > 3}
        hits = sum(1 for w in words if w in passage.lower())
        scores.append(round(hits / max(len(words), 1), 4))
    return scores


@pytest.fixture
def mock_cross_encoder() -> MagicMock:
    """Remplace CrossEncoder('BAAI/bge-reranker-base') : même méthode ``predict``, aucun poids chargé."""
    reranker = MagicMock(name="CrossEncoder")
    reranker.predict.side_effect = fake_cross_encoder_scores
    return reranker


class ScriptedLLM:
    """LLM simulé : renvoie les réponses prévues, découpées en morceaux (comme un flux de tokens)."""

    name = "faux-llm"

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict[str, Any]]] = []

    async def stream(self, messages: list[dict[str, Any]]) -> AsyncIterator[str]:
        self.calls.append(messages)
        reply = self.replies.pop(0)
        for i in range(0, len(reply), 8):
            yield reply[i : i + 8]


DOC_ANSWER = "Un panier est un couple (client, jour) [1]. Les prix sont des indices [2]."
GOOD_SQL = (
    "```sql\nSELECT colour_group_name, count(*) AS units FROM fact_sales JOIN dim_article "
    "USING (article_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 2\n```"
)


@pytest.fixture
def mock_llm() -> ScriptedLLM:
    """Question de définition : le LLM répond AUCUNE_REQUETE (pas de SQL), puis rédige la réponse."""
    return ScriptedLLM("AUCUNE_REQUETE", DOC_ANSWER)


@pytest.fixture
def mock_sql_executor() -> AsyncMock:
    """Session PostgreSQL lecture seule simulée (AsyncMock) : aucune base nécessaire."""
    executor = AsyncMock(name="ReaderExecutor")
    executor.run.return_value = (["colour_group_name", "units"], [["Black", 120], ["White", 80]])
    return executor


@pytest.fixture
def rag_engine(
    mock_qdrant_client: MagicMock, mock_embedder: MagicMock, mock_cross_encoder: MagicMock, mock_llm: ScriptedLLM
) -> Any:
    """Le vrai RAGEngine de la S3 (dense + BM25 + RRF + rerank + contexte) sur des doublures."""
    from app.services.rag_engine import RAGEngine

    return RAGEngine(mock_qdrant_client, "test_collection", mock_embedder, mock_cross_encoder, mock_llm, final_k=3)


@pytest.fixture
def make_service(rag_engine: Any, mock_sql_executor: AsyncMock) -> Any:
    """Fabrique un CopilotService complet (RAG réel sur doublures + LLM scripté + SQL simulé)."""
    from app.services.text_to_sql import CopilotService, make_rag_retrieve

    def make(llm: Any) -> CopilotService:
        rag_engine.llm = llm
        return CopilotService(make_rag_retrieve(rag_engine), llm, mock_sql_executor)

    return make


@pytest.fixture
async def async_client(make_service: Any, mock_llm: ScriptedLLM) -> AsyncIterator[httpx.AsyncClient]:
    """Client HTTPX asynchrone relié à l'application FastAPI en mémoire (ASGITransport, aucun port TCP)."""
    from app import main
    from app.routers import chat_v1

    service = make_service(mock_llm)
    main.app.dependency_overrides[main.get_service] = lambda: service  # route S4 /chat/stream
    main.app.dependency_overrides[chat_v1.get_copilot_service] = lambda: service  # route S5 /api/v1/chat/stream
    transport = httpx.ASGITransport(app=main.app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client
    finally:
        main.app.dependency_overrides.clear()
