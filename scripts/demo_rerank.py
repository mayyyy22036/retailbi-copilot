"""Démo séance 3 : candidats AVANT / APRÈS reranking + métriques de retrieval sur le golden.

Compare trois systèmes sur les questions du golden (hors questions « hors corpus ») :
  1. Dense seul (Qdrant, Top-5)
  2. Hybride dense + BM25 fusionné par RRF (Top-5)
  3. Hybride + reranker Cross-Encoder (Top-5)

Métriques : Hit@1, Recall@5 (une bonne réponse dans le Top-5), MRR@5, latences par étape.
Choisit automatiquement la question la plus parlante pour l'audit (dense raté, reranker juste),
et dit honnêtement s'il n'y en a aucune.

Exemples :
    python scripts/demo_rerank.py
    python scripts/demo_rerank.py --question g01
    python scripts/demo_rerank.py --embedder hash --reranker overlap --url :memory:   # tests uniquement
"""

from __future__ import annotations

import argparse
import json
import logging
import statistics
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from app.services.rag_engine import RAGEngine, first_relevant_rank, load_golden  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s")

SYSTEMS = (("dense", "Dense seul"), ("fused", "Hybride RRF"), ("reranked", "Hybride + reranker"))
STEPS = ("encode_ms", "dense_ms", "sparse_ms", "rrf_ms", "rerank_ms", "retrieval_ms")


def metrics(ranks: list[int | None]) -> dict:
    n = len(ranks) or 1
    return {
        "hit_at_1": sum(1 for r in ranks if r == 1) / n,
        "recall_at_5": sum(1 for r in ranks if r is not None) / n,
        "mrr_at_5": sum(1 / r for r in ranks if r) / n,
    }


def run(engine: RAGEngine, golden: list[dict]) -> dict:
    engine.corpus()
    engine.retrieve("échauffement du modèle")  # 1er appel plus lent (chargement) : non compté
    rows = []
    for item in golden:
        if not item["ground_truth_contexts"]:
            continue
        res = engine.retrieve(item["question"])
        ranks = {key: first_relevant_rank(getattr(res, key), item["ground_truth_contexts"]) for key, _ in SYSTEMS}
        rows.append(
            {
                "id": item["id"],
                "type": item["type"],
                "question": item["question"],
                "ranks": ranks,
                "timings": res.timings,
                "top5": {
                    key: [{"chunk_id": c.chunk_id, "scores": c.scores} for c in getattr(res, key)[:5]]
                    for key, _ in SYSTEMS
                },
            }
        )
    summary = {key: metrics([r["ranks"][key] for r in rows]) for key, _ in SYSTEMS}
    latency = {step: statistics.median(r["timings"][step] for r in rows) for step in STEPS} if rows else {}

    def gain(r: dict) -> int:
        dense = r["ranks"]["dense"] or 6
        return dense - 1 if r["ranks"]["reranked"] == 1 else -1

    best = max(rows, key=gain, default=None)
    showcase = best["id"] if best and gain(best) > 0 else None
    return {
        "rows": rows,
        "summary": summary,
        "latency_median_ms": latency,
        "showcase": showcase,
        "embedder": engine.embedder.name,
        "reranker": engine.reranker.name,
        "candidates": engine.fused_k,
        "n_questions": len(rows),
    }


def fmt_rank(r: int | None) -> str:
    return "✗" if r is None else str(r)


def before_after_table(row: dict) -> list[str]:
    lines = [
        "| Rang | Chunk (dense seul) | Score cosinus | Chunk (après reranker) | Score Cross-Encoder |",
        "| :-: | :--- | :-: | :--- | :-: |",
    ]
    dense, rer = row["top5"]["dense"], row["top5"]["reranked"]
    for i in range(5):
        d = dense[i] if i < len(dense) else None
        r = rer[i] if i < len(rer) else None
        d_id, d_score = (d["chunk_id"], f"{d['scores'].get('cosine', 0):.3f}") if d else ("", "")
        r_id, r_score = (r["chunk_id"], f"{r['scores'].get('cross', 0):.3f}") if r else ("", "")
        lines.append(f"| {i + 1} | {d_id} | {d_score} | {r_id} | {r_score} |")
    return lines


def render(report: dict, golden: dict[str, dict]) -> str:
    out = [
        "# Démo séance 3 — avant / après reranking",
        "",
        f"Généré le {date.today().isoformat()} avec `scripts/demo_rerank.py`. Embeddings : `{report['embedder']}`. "
        f"Reranker : `{report['reranker']}` ({report['candidates']} candidats). Questions évaluées : {report['n_questions']} (hors questions « hors corpus »).",
        "",
        "Une question est réussie quand un des chunks de référence (`ground_truth_contexts`) est dans le Top-5.",
        "",
        "## Comparaison des trois systèmes",
        "",
        "| Système | Hit@1 | Recall@5 | MRR@5 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for key, label in SYSTEMS:
        m = report["summary"][key]
        out.append(f"| {label} | {m['hit_at_1']:.0%} | {m['recall_at_5']:.0%} | {m['mrr_at_5']:.2f} |")
    out += ["", "## Latence médiane par étape (ms)", "", "| Étape | Médiane (ms) |", "| --- | ---: |"]
    for step, value in report["latency_median_ms"].items():
        out.append(f"| {step} | {value:.1f} |")
    out += [
        "",
        "## Rang de la première bonne réponse par question (✗ = absente du Top-5)",
        "",
        "| Question | Type | Dense | RRF | Reranker |",
        "| --- | --- | :-: | :-: | :-: |",
    ]
    for r in report["rows"]:
        out.append(
            f"| {r['id']} — {r['question']} | {r['type']} | {fmt_rank(r['ranks']['dense'])} | "
            f"{fmt_rank(r['ranks']['fused'])} | {fmt_rank(r['ranks']['reranked'])} |"
        )

    out += ["", "## Cas pour l'audit", ""]
    if report["showcase"]:
        row = next(r for r in report["rows"] if r["id"] == report["showcase"])
        ref = ", ".join(golden[row["id"]]["ground_truth_contexts"])
        out += [
            f"Question {row['id']} : « {row['question']} »",
            "",
            f"Chunks de référence : {ref}. Rang dense : {fmt_rank(row['ranks']['dense'])} → "
            f"rang après reranker : {fmt_rank(row['ranks']['reranked'])}.",
            "",
        ]
        out += before_after_table(row)
    else:
        out.append(
            "Aucune question où le reranker corrige un mauvais premier rang de la recherche dense sur ce "
            "golden. À dire tel quel à l'audit : le dense était déjà bon, ou le reranker n'a pas aidé."
        )

    out += ["", "## Requêtes pièges (identifiants exacts)", ""]
    for row in (r for r in report["rows"] if r["type"] == "piege_lexical"):
        out += [f"### {row['id']} — {row['question']}", ""] + before_after_table(row) + [""]
    out += [
        "## Limites",
        "",
        "- 13 questions : une question vaut environ 8 points de pourcentage. Un écart d'une question n'est pas significatif.",
        "- Le premier appel (chargement des modèles) est exclu des latences. Latences mesurées sur la machine de l'équipe (CPU).",
        "",
    ]
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="Avant / après reranking sur le golden dataset.")
    parser.add_argument("--golden", type=Path, default=ROOT / "data" / "benchmark_golden.json")
    parser.add_argument("--url", default=None, help="URL Qdrant ou ':memory:' (défaut : .env)")
    parser.add_argument("--collection", default=None)
    parser.add_argument("--embedder", default=None, help="défaut : .env, sinon BAAI/bge-m3")
    parser.add_argument("--reranker", default=None, help="défaut : BAAI/bge-reranker-base")
    parser.add_argument(
        "--candidates",
        type=int,
        default=None,
        help="candidats passés au reranker (défaut 20 ; 10 pour aller deux fois plus vite)",
    )
    parser.add_argument("--question", default=None, help="affiche aussi le détail de cette question (ex. g01)")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "demo_rerank.md")
    parser.add_argument("--json", type=Path, default=ROOT / "docs" / "demo_rerank.json")
    args = parser.parse_args()

    golden = load_golden(args.golden)
    engine = RAGEngine.from_env(
        url=args.url,
        collection=args.collection,
        embedder=args.embedder,
        reranker=args.reranker,
        with_llm=False,
        **({"fused_k": args.candidates} if args.candidates else {}),
    )
    if engine.embedder.name.startswith("hash") or engine.reranker.name == "overlap":
        print("ATTENTION : modèles factices = test de plomberie. Ces chiffres ne se présentent pas.\n")
    report = run(engine, golden)

    print("=" * 64)
    print(f"{'Système':<24}{'Hit@1':>10}{'Recall@5':>12}{'MRR@5':>10}")
    print("=" * 64)
    for key, label in SYSTEMS:
        m = report["summary"][key]
        print(f"{label:<24}{m['hit_at_1']:>10.0%}{m['recall_at_5']:>12.0%}{m['mrr_at_5']:>10.2f}")
    print("=" * 64)
    print(
        "Latence médiane : "
        + " | ".join(f"{k.replace('_ms', '')} {v:.0f} ms" for k, v in report["latency_median_ms"].items())
    )
    show = args.question or report["showcase"]
    if show:
        row = next((r for r in report["rows"] if r["id"] == show), None)
        if row:
            print(f"\nQuestion {row['id']} : {row['question']}")
            print("\n".join(before_after_table(row)))
    else:
        print("\nAucune question où le reranker corrige la recherche dense : à dire honnêtement à l'audit.")

    by_id = {g["id"]: g for g in golden}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render(report, by_id), encoding="utf-8")
    args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nRapport : {args.out}\nDonnées : {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
