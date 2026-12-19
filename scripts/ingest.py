"""Ingestion du corpus dans Qdrant — FashionBI-Copilot (séance 2).

Pipeline : lecture robuste des fichiers -> normalisation -> chunking Parent-Document ->
vectorisation par lots -> insertion asynchrone dans Qdrant (Cosine + HNSW, payload indexé).

Exemples :
    python scripts/ingest.py --dry-run                 # statistiques de chunking, sans Qdrant
    python scripts/ingest.py                           # ingestion complète (bge-m3 + Qdrant local)
    python scripts/ingest.py --recreate                # repart d'une collection vide
    python scripts/ingest.py --embedder hash --url :memory:   # test sans modèle ni serveur
    python scripts/ingest.py --strategy hybrid --dry-run      # tableaux ligne par ligne + prose 128/1024
    python scripts/ingest.py --strategy row --dry-run         # une ligne = un chunk, partout

Changer de stratégie change les chunk_id : ingérer avec --recreate, puis réaligner le golden.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rag_core.chunking import STRATEGIES, chunk_document, chunk_stats, load_corpus  # noqa: E402
from rag_core.embeddings import load_embedder  # noqa: E402
from rag_core.qdrant_store import (  # noqa: E402
    CollectionMismatchError,
    ensure_collection,
    index_chunks,
    is_local,
    make_client,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ingest")


def load_env() -> None:
    """Charge le fichier .env s'il existe (python-dotenv est optionnel)."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(ROOT / ".env")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ingestion du corpus dans Qdrant.")
    parser.add_argument("--input-dir", type=Path, default=ROOT / "data" / "raw" / "corpus")
    parser.add_argument("--collection", default=os.getenv("QDRANT_COLLECTION_NAME", "fashionbi_docs"))
    parser.add_argument("--url", default=None, help="URL Qdrant, ou ':memory:' (défaut : hôte/port du .env)")
    parser.add_argument(
        "--embedder", default=None, help="modèle sentence-transformers ou 'hash' (défaut : .env, sinon BAAI/bge-m3)"
    )
    parser.add_argument(
        "--strategy",
        choices=STRATEGIES,
        default="parent_document",
        help="parent_document (défaut), recursive, row (une ligne = un chunk) ou hybrid (lignes de tableau + prose parent_document)",
    )
    parser.add_argument(
        "--child-size", type=int, default=int(os.getenv("CHUNK_CHILD_SIZE", 128)), help="taille d'un chunk, en tokens"
    )
    parser.add_argument(
        "--parent-size",
        type=int,
        default=int(os.getenv("CHUNK_PARENT_SIZE", 1024)),
        help="taille d'un parent, en tokens",
    )
    parser.add_argument(
        "--overlap", type=int, default=int(os.getenv("CHUNK_OVERLAP", 16)), help="chevauchement, en tokens"
    )
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--concurrency", type=int, default=2, help="insertions simultanées")
    parser.add_argument("--hnsw-m", type=int, default=16)
    parser.add_argument("--ef-construct", type=int, default=100)
    parser.add_argument("--recreate", action="store_true", help="supprime et recrée la collection")
    parser.add_argument(
        "--dry-run", action="store_true", help="découpe et affiche les statistiques, sans vectoriser ni insérer"
    )
    parser.add_argument("--stats-json", type=Path, default=None, help="écrit les statistiques dans ce fichier JSON")
    return parser.parse_args()


def print_stats(stats: dict, child_size: int) -> None:
    print("\n" + "=" * 70)
    print("STATISTIQUES DE CHUNKING")
    print("=" * 70)
    print(f"Documents : {stats['documents']}   Parents : {stats['parents']}   Chunks : {stats['chunks']}")
    print(
        f"Tokens par chunk : min {stats['tokens_min']} | moyenne {stats['tokens_mean']} | "
        f"p95 {stats['tokens_p95']} | max {stats['tokens_max']}  (cible : {child_size})"
    )
    print(f"Chunks au-dessus de la cible (blocs atomiques) : {stats['oversized']}")
    print("Par catégorie : " + ", ".join(f"{k}={v}" for k, v in sorted(stats["by_category"].items())))
    print("=" * 70 + "\n")


async def run(args: argparse.Namespace) -> int:
    started = time.perf_counter()

    documents, skipped = load_corpus(args.input_dir)
    for name, reason in skipped:
        logger.info("Ignoré : %s (%s)", name, reason)
    if not documents:
        logger.error("Aucun document à indexer dans %s", args.input_dir)
        return 1
    logger.info("%d document(s) lu(s) dans %s", len(documents), args.input_dir)

    chunks = []
    for doc in documents:
        doc_chunks = chunk_document(doc, args.strategy, args.child_size, args.parent_size, args.overlap)
        logger.info("  %-24s -> %3d chunks", doc.source, len(doc_chunks))
        chunks.extend(doc_chunks)

    stats = chunk_stats(chunks, args.child_size)
    print_stats(stats, args.child_size)
    if args.stats_json:
        args.stats_json.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.dry_run:
        logger.info("Mode --dry-run : aucune vectorisation ni insertion.")
        return 0

    logger.info("Chargement du modèle d'embeddings...")
    embedder = load_embedder(args.embedder)
    logger.info("Modèle prêt : %s (dimension %d)", embedder.name, embedder.dimension)

    client = make_client(args.url, async_mode=True)
    try:
        status = await ensure_collection(
            client,
            args.collection,
            embedder.dimension,
            recreate=args.recreate,
            hnsw_m=args.hnsw_m,
            ef_construct=args.ef_construct,
            payload_indexes=not is_local(args.url),
        )
        logger.info(
            "Collection '%s' %s (Cosine, HNSW m=%d, ef_construct=%d)",
            args.collection,
            status,
            args.hnsw_m,
            args.ef_construct,
        )

        def progress(done: int, total: int) -> None:
            logger.info("Progression : %d / %d points insérés", done, total)

        inserted = await index_chunks(
            client,
            args.collection,
            chunks,
            embedder,
            batch_size=args.batch_size,
            concurrency=args.concurrency,
            progress=progress,
        )
        count = (await client.count(args.collection, exact=True)).count
    finally:
        await client.close()

    elapsed = time.perf_counter() - started
    print("\n" + "=" * 70)
    print(f"INGESTION TERMINÉE en {elapsed:.1f} s")
    print(f"Chunks préparés : {len(chunks)} | insérés : {inserted} | points dans la collection : {count}")
    print("=" * 70)
    if count < len(chunks):
        logger.error("La collection contient moins de points que de chunks préparés.")
        return 1
    return 0


def main() -> None:
    load_env()
    args = parse_args()
    try:
        sys.exit(asyncio.run(run(args)))
    except CollectionMismatchError as exc:
        logger.error("%s", exc)
        sys.exit(2)
    except FileNotFoundError as exc:
        logger.error("%s", exc)
        sys.exit(2)


if __name__ == "__main__":
    main()
