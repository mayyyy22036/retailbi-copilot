"""PoC RAG hybride (livrable immédiat de la séance 3) : une question, de bout en bout.

Affiche le Top-5 dense seul, le Top-5 après RRF + reranker, puis la réponse du LLM en
streaming et la latence de chaque étape.

Exemples :
    python scripts/rag_hybrid_poc.py "Que contient la colonne sales_channel_id ?"
    python scripts/rag_hybrid_poc.py "..." --no-llm          # retrieval seul, sans clé API
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from app.services.rag_engine import RAGEngine  # noqa: E402

STEP_LABELS = [
    ("encode_ms", "1. Encodage de la requête (bi-encoder)", 30),
    ("dense_ms", "2. Recherche dense Qdrant (Top-20)", 40),
    ("sparse_ms", "3. Recherche BM25 (Top-20)", 15),
    ("rrf_ms", "4. Fusion RRF", 5),
    ("rerank_ms", "5. Reranking Cross-Encoder", 150),
    ("ttft_ms", "6. Premier token du LLM (TTFT)", 600),
]


def show(title: str, chunks, score: str) -> None:
    print(f"\n--- {title} ---")
    for i, c in enumerate(chunks[:5], start=1):
        print(f"[{i}] {score} {c.scores.get(score, 0):7.3f} | {c.chunk_id:<34} | {c.content[:70]}")


async def main_async(args: argparse.Namespace) -> int:
    engine = RAGEngine.from_env(url=args.url, embedder=args.embedder, reranker=args.reranker,
                                with_llm=not args.no_llm)
    engine.retrieve("échauffement")              # chargement des modèles, hors chronométrage
    print(f"Question : {args.question}")
    result = engine.retrieve(args.question)
    show("AVANT : recherche dense seule", result.dense, "cosine")
    show("APRÈS : hybride RRF + Cross-Encoder", result.reranked, "cross")
    timings = dict(result.timings)

    if not args.no_llm:
        print("\n--- Réponse du LLM ---")
        async for event in engine.query_rag(args.question):
            if event["type"] == "token":
                print(event["text"], end="", flush=True)
            elif event["type"] == "done":
                timings = event["timings"]
        print()

    print("\n--- Latence par étape ---")
    for key, label, sla in STEP_LABELS:
        if key in timings:
            status = "OK" if timings[key] < sla else "hors SLA"
            print(f"{label:<42} {timings[key]:8.1f} ms   (SLA < {sla} ms : {status})")
    if "first_token_e2e_ms" in timings:
        print(f"{'Total avant affichage du 1er mot':<42} {timings['first_token_e2e_ms']:8.1f} ms   (SLA < 1000 ms)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="PoC RAG hybride : une question de bout en bout.")
    parser.add_argument("question")
    parser.add_argument("--url", default=None)
    parser.add_argument("--embedder", default=None)
    parser.add_argument("--reranker", default=None)
    parser.add_argument("--no-llm", action="store_true", help="retrieval seul (pas de clé API nécessaire)")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
