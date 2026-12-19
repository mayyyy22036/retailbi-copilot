"""Test de recherche sémantique Top-k avec filtre — FashionBI-Copilot (séance 2).

Exemples :
    python scripts/search_test.py --query "Comment calcule-t-on le panier moyen ?"
    python scripts/search_test.py --query "colonne des couleurs" --category dictionnaire
    python scripts/search_test.py --query "âge d'un client" --doc-id regles_metier --parent
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rag_core.embeddings import load_embedder  # noqa: E402
from rag_core.qdrant_store import build_filter, make_client  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("search_test")

DEFAULT_QUERY = "Comment calcule-t-on le panier moyen ?"


def load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(ROOT / ".env")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Recherche Top-k dans Qdrant, avec filtre optionnel.")
    parser.add_argument("--query", "-q", default=DEFAULT_QUERY)
    parser.add_argument("--top-k", "-k", type=int, default=5)
    parser.add_argument("--collection", default=os.getenv("QDRANT_COLLECTION_NAME", "fashionbi_docs"))
    parser.add_argument("--url", default=None, help="URL Qdrant (défaut : hôte/port du .env)")
    parser.add_argument("--embedder", default=None, help="doit être le modèle utilisé à l'ingestion")
    parser.add_argument("--category", help="filtre : glossaire | dictionnaire | regles")
    parser.add_argument("--type-objet", help="filtre : kpi | colonne | regle")
    parser.add_argument("--table", help="filtre sur la table concernée")
    parser.add_argument("--doc-id", help="filtre sur un document")
    parser.add_argument(
        "--parent", action="store_true", help="affiche le parent (section complète) au lieu de l'extrait"
    )
    return parser.parse_args()


def main() -> int:
    load_env()
    args = parse_args()

    client = make_client(args.url)
    names = {c.name for c in client.get_collections().collections}
    if args.collection not in names:
        logger.error(
            "Collection '%s' introuvable. Lance d'abord : python scripts/ingest.py (collections présentes : %s)",
            args.collection,
            sorted(names) or "aucune",
        )
        return 2
    total = client.count(args.collection, exact=True).count

    embedder = load_embedder(args.embedder)
    query_filter = build_filter(
        category=args.category, type_objet=args.type_objet, table=args.table, doc_id=args.doc_id
    )

    started = time.perf_counter()
    vector = embedder.encode([args.query])[0]
    results = client.search(
        collection_name=args.collection,
        query_vector=vector,
        query_filter=query_filter,
        limit=args.top_k,
    )
    latency_ms = (time.perf_counter() - started) * 1000

    active = {
        k: v
        for k, v in (
            ("category", args.category),
            ("type_objet", args.type_objet),
            ("table", args.table),
            ("doc_id", args.doc_id),
        )
        if v
    }
    print("\n" + "=" * 80)
    print(f"Question : {args.query}")
    print(f"Collection : {args.collection} ({total} points) | Modèle : {embedder.name}")
    print(f"Filtre : {active or 'aucun'} | Latence (embedding + recherche) : {latency_ms:.0f} ms")
    print("=" * 80)

    if not results:
        print("\nAucun résultat. Vérifie le filtre ou la collection.\n")
        return 0

    stored = results[0].payload.get("embedder")
    if stored and stored != embedder.name:
        logger.warning(
            "Les chunks ont été vectorisés avec '%s' mais la requête utilise '%s' : scores sans valeur.",
            stored,
            embedder.name,
        )

    for rank, hit in enumerate(results, start=1):
        p = hit.payload or {}
        print(f"\n[Rang {rank}] Score cosinus : {hit.score:.4f}")
        print(
            f"  Source : {p.get('source')} | doc_id : {p.get('doc_id')} | page : {p.get('page')} | catégorie : {p.get('category')}"
        )
        print(f"  Section : {p.get('section')} | chunk_id : {p.get('chunk_id')}")
        text = p.get("parent_content") if args.parent else p.get("content", "")
        text = (text or "").strip()
        print(
            "  "
            + ("Parent : " if args.parent else "Extrait : ")
            + (text if args.parent else text[:250].replace("\n", " ") + ("..." if len(text) > 250 else ""))
        )
    print("\n" + "=" * 80 + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
