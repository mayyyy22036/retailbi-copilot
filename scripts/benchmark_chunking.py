"""Benchmark de chunking : Recall@5 sur 10 questions de référence — FashionBI-Copilot (séance 2).

Pour chaque configuration de découpage, le script indexe le corpus dans une collection Qdrant
en mémoire (aucun serveur requis), pose les questions de ``data/eval/benchmark_questions.jsonl``
et vérifie si une section de référence apparaît dans le Top-5.

Exemples :
    python scripts/benchmark_chunking.py --embedder BAAI/bge-m3 --out docs/benchmark_chunking.md
    python scripts/benchmark_chunking.py --embedder hash --configs recursive:256 recursive:512
    python scripts/benchmark_chunking.py --embedder BAAI/bge-m3 --configs parent:128:1024 row hybrid:128:1024

IMPORTANT : l'embedder ``hash`` ne sert qu'à tester le script. Seuls les résultats obtenus avec
un vrai modèle (bge-m3) peuvent figurer dans le rapport.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from qdrant_client import AsyncQdrantClient  # noqa: E402

from rag_core.chunking import chunk_document, chunk_stats, load_corpus  # noqa: E402
from rag_core.embeddings import load_embedder  # noqa: E402
from rag_core.qdrant_store import ensure_collection, index_chunks  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("benchmark")

DEFAULT_CONFIGS = ["parent:128:1024", "recursive:256", "recursive:512"]
TOP_K = 5


@dataclass(frozen=True)
class Config:
    strategy: str
    child_size: int
    parent_size: int
    overlap: int

    @property
    def label(self) -> str:
        if self.strategy == "parent_document":
            return f"Parent-Document {self.child_size}/{self.parent_size}"
        if self.strategy == "row":
            return "Ligne = chunk"
        if self.strategy == "hybrid":
            return f"Hybride lignes + {self.child_size}/{self.parent_size}"
        return f"Récursif {self.child_size}"


def parse_config(spec: str) -> Config:
    """``parent:128:1024[:overlap]``, ``recursive:256[:overlap]``, ``row[:parent]`` ou ``hybrid:128:1024[:overlap]``."""
    parts = spec.split(":")
    kind = parts[0].lower()
    try:
        if kind in ("parent", "parent_document"):
            child, parent = int(parts[1]), int(parts[2])
            overlap = int(parts[3]) if len(parts) > 3 else 16
            return Config("parent_document", child, parent, overlap)
        if kind == "row":
            parent = int(parts[1]) if len(parts) > 1 else 1024
            return Config("row", 128, parent, 0)
        if kind == "hybrid":
            child = int(parts[1]) if len(parts) > 1 else 128
            parent = int(parts[2]) if len(parts) > 2 else 1024
            overlap = int(parts[3]) if len(parts) > 3 else 16
            return Config("hybrid", child, parent, overlap)
        if kind == "recursive":
            size = int(parts[1])
            overlap = int(parts[2]) if len(parts) > 2 else 32
            return Config("recursive", size, size, overlap)
    except (IndexError, ValueError):
        pass
    raise argparse.ArgumentTypeError(
        f"configuration invalide : '{spec}' (ex. parent:128:1024, recursive:256, row ou hybrid:128:1024)"
    )


def load_questions(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def is_hit(payload: dict, gold: list[dict]) -> bool:
    """Vrai si le chunk contient du texte d'une section de référence."""
    covered = set(payload.get("sections") or [payload.get("section")])
    return any(g["doc_id"] == payload["doc_id"] and g["section"] in covered for g in gold)


def chance_at_k(chunks, gold: list[dict], k: int = TOP_K) -> float:
    """Probabilité qu'un tirage au hasard de k chunks contienne au moins un bon chunk.

    C'est la valeur « sans retrieval » : le Recall@k n'a de sens que s'il la dépasse nettement.
    Avec peu de gros chunks, le Top-k couvre une grande part du corpus et cette valeur est élevée.
    """
    total = len(chunks)
    good = sum(1 for c in chunks if is_hit({"doc_id": c.doc_id, "sections": list(c.sections)}, gold))
    if total <= k:
        return 1.0 if good else 0.0
    return 1 - math.comb(total - good, k) / math.comb(total, k)


async def run_config(config: Config, documents, questions, embedder) -> dict:
    chunks = []
    for doc in documents:
        chunks.extend(chunk_document(doc, config.strategy, config.child_size, config.parent_size, config.overlap))

    client = AsyncQdrantClient(":memory:")
    try:
        await ensure_collection(client, "bench", embedder.dimension, payload_indexes=False)
        await index_chunks(client, "bench", chunks, embedder)

        ranks: list[int | None] = []
        context_tokens: list[int] = []
        for question in questions:
            vector = (await asyncio.to_thread(embedder.encode, [question["question"]]))[0]
            hits = await client.search(collection_name="bench", query_vector=vector, limit=TOP_K)
            rank = next((i for i, h in enumerate(hits, 1) if is_hit(h.payload, question["gold"])), None)
            ranks.append(rank)
            context_tokens.append(sum(h.payload["tokens"] for h in hits))
    finally:
        await client.close()

    n = len(questions)
    return {
        "config": config,
        "stats": chunk_stats(chunks, config.child_size),
        "ranks": ranks,
        "recall_at_1": sum(1 for r in ranks if r == 1) / n,
        "recall_at_5": sum(1 for r in ranks if r is not None) / n,
        "mrr": sum(1 / r for r in ranks if r) / n,
        "chance_at_5": sum(chance_at_k(chunks, q["gold"]) for q in questions) / n,
        "context_tokens": sum(context_tokens) / n,
    }


def render_markdown(results: list[dict], questions: list[dict], embedder_name: str, questions_path: Path) -> str:
    lines = [
        "# Benchmark de chunking — Recall@5",
        "",
        f"Généré le {date.today().isoformat()} avec `scripts/benchmark_chunking.py`.",
        f"Modèle d'embeddings : `{embedder_name}`. Questions : {len(questions)} (`{questions_path.name}`). Top-k : {TOP_K}.",
        "",
        "Une question est réussie quand le Top-5 contient un chunk issu d'une section de référence.",
        "",
        "## Résultats par configuration",
        "",
        "| Configuration | Chunks | Tokens moy. / max | Recall@1 | Recall@5 | MRR@5 | Hasard@5 | Contexte Top-5 (tokens) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in results:
        s = r["stats"]
        lines.append(
            f"| {r['config'].label} | {s['chunks']} | {s['tokens_mean']} / {s['tokens_max']} | "
            f"{r['recall_at_1']:.0%} | {r['recall_at_5']:.0%} | {r['mrr']:.2f} | "
            f"{r['chance_at_5']:.0%} | {r['context_tokens']:.0f} |"
        )

    lines += ["", "## Détail par question (rang de la première bonne section, ✗ = absente du Top-5)", ""]
    lines.append("| Question | " + " | ".join(r["config"].label for r in results) + " |")
    lines.append("| --- | " + " | ".join("---:" for _ in results) + " |")
    for i, q in enumerate(questions):
        cells = [("✗" if r["ranks"][i] is None else str(r["ranks"][i])) for r in results]
        lines.append(f"| {q['id']} — {q['question']} | " + " | ".join(cells) + " |")

    lines += [
        "",
        "## Lecture et limites",
        "",
        "- **Hasard@5** est la probabilité d'obtenir la bonne section en tirant 5 chunks au hasard. Un Recall@5 n'est probant que s'il dépasse nettement cette valeur : avec peu de gros chunks, le Top-5 couvre déjà une grande part du corpus et le Recall@5 est mécaniquement élevé.",
        "- **Contexte Top-5** est le volume de texte renvoyé par la recherche. De gros chunks renvoient beaucoup plus de contexte au LLM, ce qui coûte en tokens et peut diluer la réponse.",
        "- Avec 10 questions, chaque question vaut 10 points de pourcentage : une différence d'une seule question n'est pas significative.",
        "- Les tailles sont des approximations (un token par mot ou signe de ponctuation), plus basses que celles du tokenizer du modèle.",
        "- Avec un chevauchement, un chunk récursif peut contenir la fin d'une section et le début de la suivante : il compte alors pour les deux.",
        "- Le corpus est petit (quelques dizaines de sections) : refaire la mesure quand le corpus grossit.",
        "- **Ligne = chunk / Hybride** : un chunk par ligne de tableau (une colonne du dictionnaire), préfixé de sa table. Beaucoup de petits chunks : Hasard@5 baisse, et le Top-5 renvoie peu de tokens. Le LLM reçoit quand même la section complète (parent).",
        "",
        "## Reproduire",
        "",
        "```bash",
        f"python scripts/benchmark_chunking.py --embedder {embedder_name} --out docs/benchmark_chunking.md",
        "```",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark Recall@5 de plusieurs découpages.")
    parser.add_argument("--input-dir", type=Path, default=ROOT / "data" / "raw" / "corpus")
    parser.add_argument("--questions", type=Path, default=ROOT / "data" / "eval" / "benchmark_questions.jsonl")
    parser.add_argument("--embedder", default=None, help="modèle sentence-transformers ou 'hash' (test uniquement)")
    parser.add_argument("--configs", nargs="+", type=parse_config, default=[parse_config(c) for c in DEFAULT_CONFIGS])
    parser.add_argument("--out", type=Path, default=None, help="fichier markdown de sortie")
    args = parser.parse_args()

    documents, _ = load_corpus(args.input_dir)
    questions = load_questions(args.questions)
    embedder = load_embedder(args.embedder)
    if embedder.name.startswith("hash"):
        print(
            "ATTENTION : embedder 'hash' = test de plomberie. Ces chiffres ne mesurent pas la qualité du retrieval.\n"
        )

    results = []
    for config in args.configs:
        print(f"-> {config.label} ...")
        results.append(asyncio.run(run_config(config, documents, questions, embedder)))

    print("\n" + "=" * 78)
    print(f"{'Configuration':<26}{'Chunks':>7}{'R@1':>6}{'R@5':>6}{'MRR':>6}{'Hasard@5':>10}{'Ctx tok.':>10}")
    print("=" * 78)
    for r in results:
        print(
            f"{r['config'].label:<26}{r['stats']['chunks']:>7}{r['recall_at_1']:>6.0%}{r['recall_at_5']:>6.0%}"
            f"{r['mrr']:>6.2f}{r['chance_at_5']:>10.0%}{r['context_tokens']:>10.0f}"
        )
    print("=" * 78)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(render_markdown(results, questions, embedder.name, args.questions), encoding="utf-8")
        print(f"\nRapport écrit : {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
