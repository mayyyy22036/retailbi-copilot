"""Compare le reranker float32 et int8 sur le golden (séance 5) : latence ET qualité, sur les mêmes candidats.

    python scripts/bench_reranker.py               # 3 répétitions par question
    python scripts/bench_reranker.py --repeat 5

Pour chaque question : recherche dense + BM25 + RRF une seule fois (mêmes candidats pour les deux variantes),
puis chaque variante note les candidats. Mesures : latence médiane du reranking, Hit@1, MRR@5, AUC, et accord
du top-1 entre les deux variantes. Aucun appel LLM. Résultat dans docs/bench_reranker.json.

Décision (anti-vibe-check) : activer RERANKER_QUANTIZE=1 seulement si la latence baisse nettement ET que Hit@1 /
MRR@5 ne baissent pas. Après changement, relancer scripts/calibrate_confidence.py (les scores bougent).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))


def load_calibration_helpers():
    spec = importlib.util.spec_from_file_location("calibrate_confidence", ROOT / "scripts" / "calibrate_confidence.py")
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def evaluate(variant, cases, repeat: int, is_relevant, auc) -> dict:
    variant.predict([("échauffement", "texte")])  # premier appel hors chronométrage
    latencies, hits, rr, scores_all, labels_all, top1 = [], [], [], [], [], {}
    for case in cases:
        pairs = [(case["question"], c.rerank_text) for c in case["cands"]]
        times = []
        for _ in range(repeat):
            t0 = time.perf_counter()
            scores = variant.predict(pairs)
            times.append((time.perf_counter() - t0) * 1000)
        latencies.append(statistics.median(times))
        ranked = sorted(zip(scores, case["cands"]), key=lambda t: t[0], reverse=True)
        labels = [is_relevant(c.chunk_id, c.parent_id, case["gold"]) for _, c in ranked]
        top1[case["id"]] = ranked[0][1].chunk_id if ranked else None
        scores_all += [s for s, _ in ranked]
        labels_all += [1 if y else 0 for y in labels]
        if case["gold"]:
            hits.append(1.0 if labels and labels[0] else 0.0)
            first = next((i for i, y in enumerate(labels[:5], start=1) if y), None)
            rr.append(1.0 / first if first else 0.0)
    return {
        "name": variant.name,
        "latence_mediane_ms": round(statistics.median(latencies), 1),
        "latence_p90_ms": round(sorted(latencies)[int(0.9 * (len(latencies) - 1))], 1),
        "hit_at_1": round(statistics.mean(hits), 4) if hits else None,
        "mrr_at_5": round(statistics.mean(rr), 4) if rr else None,
        "auc": round(auc(scores_all, labels_all), 4),
        "top1": top1,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--golden", type=Path, default=ROOT / "data" / "benchmark_golden.json")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "bench_reranker.json")
    args = parser.parse_args()

    from app.services.confidence import auc
    from app.services.rag_engine import (
        DEFAULT_RERANKER,
        CrossEncoderReranker,
        RAGEngine,
        load_golden,
        reciprocal_rank_fusion,
    )

    if "quantize" not in CrossEncoderReranker.__init__.__code__.co_varnames:
        print("[ERREUR] lancez d'abord : python scripts/patch_s5_reranker.py")
        return 1
    helpers = load_calibration_helpers()
    model = os.getenv("RERANKER_MODEL_NAME") or DEFAULT_RERANKER
    engine = RAGEngine.from_env(with_llm=False, reranker="overlap")  # pas de 3e modèle : candidats seulement
    engine.corpus()
    cases = []
    for item in load_golden(args.golden):
        timings: dict[str, float] = {}
        dense = engine.dense_search(item["question"], timings)
        sparse = engine.sparse_search(item["question"], timings)
        fused = reciprocal_rank_fusion([dense, sparse], k=engine.rrf_k, top_n=engine.fused_k)
        cases.append(
            {
                "id": item.get("id"),
                "question": item["question"],
                "cands": fused,
                "gold": set(item.get("ground_truth_contexts", [])),
            }
        )
    print(f"Golden : {len(cases)} questions, {engine.fused_k} candidats chacune, {args.repeat} répétitions")

    results = []
    for quantize in (False, True):
        variant = CrossEncoderReranker(model, quantize=quantize)
        if quantize and not variant.quantized:
            print("[ATTENTION] quantification int8 impossible sur cette machine (voir l'avertissement ci-dessus).")
            break
        results.append(evaluate(variant, cases, args.repeat, helpers.is_relevant, auc))

    print()
    print(f"{'variante':38} {'médiane':>9} {'p90':>9} {'Hit@1':>7} {'MRR@5':>7} {'AUC':>7}")
    for r in results:
        print(
            f"{r['name'][:38]:38} {r['latence_mediane_ms']:>7.0f}ms {r['latence_p90_ms']:>7.0f}ms "
            f"{r['hit_at_1']:>7.2%} {r['mrr_at_5']:>7.3f} {r['auc']:>7.3f}"
        )
    if len(results) == 2:
        same = sum(results[0]["top1"][k] == results[1]["top1"][k] for k in results[0]["top1"])
        gain = 1 - results[1]["latence_mediane_ms"] / results[0]["latence_mediane_ms"]
        print(f"\nTop-1 identique : {same}/{len(cases)} questions ; gain de latence : {gain:.0%}")
        ok = (
            gain >= 0.25
            and results[1]["hit_at_1"] >= results[0]["hit_at_1"]
            and results[1]["mrr_at_5"] >= results[0]["mrr_at_5"] - 0.01
        )
        print(
            "Conclusion :",
            "int8 recommandé (plus rapide, qualité gardée) -> RERANKER_QUANTIZE=1 dans le .env,"
            " puis relancer calibrate_confidence.py"
            if ok
            else "garder float32 (gain trop faible ou qualité en baisse)",
        )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(
            {"repeat": args.repeat, "n_questions": len(cases), "results": results}, ensure_ascii=False, indent=2
        ),
        encoding="utf-8",
    )
    print(f"Écrit : {args.out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
