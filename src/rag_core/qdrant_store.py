"""Accès à Qdrant : collection, indexation par lots asynchrone, filtres.

Les identifiants de points sont des UUID v5 déterministes : relancer l'ingestion met à jour
les mêmes points au lieu de créer des doublons.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections.abc import Callable

from qdrant_client import AsyncQdrantClient, QdrantClient, models

from .chunking import Chunk, embedding_text
from .embeddings import Embedder

logger = logging.getLogger("rag_core.qdrant")

_POINT_NAMESPACE = uuid.UUID("6f1d7a0e-5c1b-4b8e-9d57-3a2f6c8e1b10")

# Champs de payload indexés pour le filtrage à chaud.
PAYLOAD_INDEXES: dict[str, models.PayloadSchemaType] = {
    "category": models.PayloadSchemaType.KEYWORD,
    "doc_id": models.PayloadSchemaType.KEYWORD,
    "type_objet": models.PayloadSchemaType.KEYWORD,
    "table": models.PayloadSchemaType.KEYWORD,
    "source": models.PayloadSchemaType.KEYWORD,
    "section": models.PayloadSchemaType.KEYWORD,
    "page": models.PayloadSchemaType.INTEGER,
}


class CollectionMismatchError(RuntimeError):
    """La collection existante n'a pas la dimension du modèle d'embeddings demandé."""


def resolve_url(url: str | None = None) -> str | None:
    return url or os.getenv("QDRANT_URL") or None


def is_local(url: str | None) -> bool:
    """Vrai pour les modes sans serveur (``:memory:`` ou ``path:<dossier>``), sans index de payload."""
    url = resolve_url(url)
    return url == ":memory:" or bool(url and url.startswith("path:"))


def make_client(url: str | None = None, *, async_mode: bool = False):
    """Crée un client.

    ``url`` : ``:memory:`` (tests), ``path:<dossier>`` (stockage local sur disque, sans serveur),
    une URL http, ou None (hôte et port lus dans le .env).
    """
    client_class = AsyncQdrantClient if async_mode else QdrantClient
    url = resolve_url(url)
    if url == ":memory:":
        return client_class(":memory:")
    if url and url.startswith("path:"):
        return client_class(path=url[len("path:"):])
    if url:
        return client_class(url=url, timeout=60)
    host = os.getenv("QDRANT_HOST", "localhost")
    port = int(os.getenv("QDRANT_REST_PORT", "6333"))
    return client_class(host=host, port=port, timeout=60)


def _vector_size(info) -> int:
    vectors = info.config.params.vectors
    if hasattr(vectors, "size"):
        return int(vectors.size)
    raise CollectionMismatchError("la collection utilise des vecteurs nommés, non pris en charge ici")


async def ensure_collection(
    client: AsyncQdrantClient,
    name: str,
    dimension: int,
    *,
    recreate: bool = False,
    hnsw_m: int = 16,
    ef_construct: int = 100,
    payload_indexes: bool = True,
) -> str:
    """Crée la collection (Cosine + HNSW) si besoin. Retourne « créée », « recréée » ou « existante »."""
    existing = {c.name for c in (await client.get_collections()).collections}
    status = "créée"
    if name in existing:
        if recreate:
            await client.delete_collection(name)
            status = "recréée"
        else:
            size = _vector_size(await client.get_collection(name))
            if size != dimension:
                raise CollectionMismatchError(
                    f"La collection '{name}' a des vecteurs de dimension {size}, "
                    f"mais le modèle produit {dimension}. Relancer avec --recreate."
                )
            return "existante"

    await client.create_collection(
        collection_name=name,
        vectors_config=models.VectorParams(size=dimension, distance=models.Distance.COSINE),
        hnsw_config=models.HnswConfigDiff(m=hnsw_m, ef_construct=ef_construct),
    )
    if payload_indexes:
        for field, schema in PAYLOAD_INDEXES.items():
            await client.create_payload_index(name, field_name=field, field_schema=schema)
    return status


def point_id(chunk: Chunk) -> str:
    """UUID v5 déterministe : même chunk, même identifiant."""
    return str(uuid.uuid5(_POINT_NAMESPACE, f"{chunk.strategy}:{chunk.chunk_id}"))


def build_payload(chunk: Chunk, embedder_name: str) -> dict:
    return {
        "doc_id": chunk.doc_id,
        "source": chunk.source,
        "page": chunk.page,
        "chunk_id": chunk.chunk_id,
        "parent_id": chunk.parent_id,
        "category": chunk.category,
        "type_objet": chunk.type_objet,
        "table": chunk.table,
        "date": chunk.date,
        "section": chunk.section,
        "sections": list(chunk.sections),
        "content": chunk.content,
        "parent_content": chunk.parent_content,
        "tokens": chunk.tokens,
        "strategy": chunk.strategy,
        "embedder": embedder_name,
    }


def build_points(
    chunks: list[Chunk], vectors: list[list[float]], embedder_name: str
) -> list[models.PointStruct]:
    return [
        models.PointStruct(id=point_id(c), vector=vec, payload=build_payload(c, embedder_name))
        for c, vec in zip(chunks, vectors, strict=True)
    ]


async def upsert_with_retry(
    client: AsyncQdrantClient,
    collection: str,
    points: list[models.PointStruct],
    *,
    retries: int = 3,
    base_delay: float = 1.0,
) -> None:
    """Insère un lot, avec réessais à délai exponentiel en cas d'erreur réseau."""
    for attempt in range(1, retries + 1):
        try:
            await client.upsert(collection_name=collection, points=points, wait=True)
            return
        except Exception as exc:  # noqa: BLE001 - on relance après le dernier essai
            if attempt == retries:
                raise
            delay = base_delay * 2 ** (attempt - 1)
            logger.warning("Lot en échec (essai %d/%d) : %s. Nouvel essai dans %.1f s", attempt, retries, exc, delay)
            await asyncio.sleep(delay)


async def index_chunks(
    client: AsyncQdrantClient,
    collection: str,
    chunks: list[Chunk],
    embedder: Embedder,
    *,
    batch_size: int = 64,
    concurrency: int = 2,
    progress: Callable[[int, int], None] | None = None,
) -> int:
    """Vectorise et insère les chunks par lots.

    La vectorisation (calcul, exécutée dans un thread pour ne pas bloquer la boucle asyncio)
    d'un lot se recouvre avec l'insertion réseau des lots précédents. ``concurrency`` borne le
    nombre d'insertions simultanées.
    """
    total = len(chunks)
    semaphore = asyncio.Semaphore(concurrency)
    inserted = 0

    async def insert(points: list[models.PointStruct]) -> None:
        nonlocal inserted
        try:
            await upsert_with_retry(client, collection, points)
            inserted += len(points)
            if progress:
                progress(inserted, total)
        finally:
            semaphore.release()

    tasks: list[asyncio.Task] = []
    for start in range(0, total, batch_size):
        batch = chunks[start : start + batch_size]
        vectors = await asyncio.to_thread(embedder.encode, [embedding_text(c) for c in batch])
        points = build_points(batch, vectors, embedder.name)
        await semaphore.acquire()
        tasks.append(asyncio.create_task(insert(points)))

    results = await asyncio.gather(*tasks, return_exceptions=True)
    errors = [r for r in results if isinstance(r, Exception)]
    if errors:
        raise RuntimeError(f"{len(errors)} lot(s) en échec, premier : {errors[0]!r}")
    return inserted


def build_filter(
    *,
    category: str | None = None,
    type_objet: str | None = None,
    table: str | None = None,
    doc_id: str | None = None,
    source: str | None = None,
) -> models.Filter | None:
    """Filtre « et » sur les champs de payload renseignés. None s'il n'y a aucune condition."""
    conditions = {
        "category": category,
        "type_objet": type_objet,
        "table": table,
        "doc_id": doc_id,
        "source": source,
    }
    must = [
        models.FieldCondition(key=key, match=models.MatchValue(value=value))
        for key, value in conditions.items()
        if value
    ]
    return models.Filter(must=must) if must else None
