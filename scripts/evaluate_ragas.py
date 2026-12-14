"""Évaluation Ragas du moteur RAG hybride (séance 3).

Étape 1 : le moteur répond aux questions du golden -> docs/eval_answers.json
          (réponse, contextes envoyés au LLM, latences).
Étape 2 : Ragas note chaque réponse avec un LLM juge -> docs/eval_ragas.json
          Faithfulness (fidélité au contexte), Answer Relevancy (pertinence), Context Recall.

Les questions « hors corpus » ne passent pas dans Ragas (il n'y a pas de contexte à juger) :
on vérifie à la place que le moteur refuse bien (« Le corpus ne permet pas de conclure. »).

Exemples :
    python scripts/evaluate_ragas.py                       # tout le golden
    python scripts/evaluate_ragas.py --limit 5             # 5 premières questions
    python scripts/evaluate_ragas.py --reuse-answers       # réutilise les réponses déjà générées
    python scripts/evaluate_ragas.py --max-workers 1       # si le plan gratuit renvoie des 429
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import statistics
import os
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from app.services.rag_engine import PROVIDERS, RAGEngine, _load_dotenv, load_golden  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s")
warnings.filterwarnings("ignore", category=DeprecationWarning)
os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")   # pas de télémétrie Ragas

METRICS = ("faithfulness", "answer_relevancy", "context_recall")


def is_refusal(answer: str) -> bool:
    """Vrai si la réponse est un refus net (« Le corpus ne permet pas de conclure. »), pas une réponse
    complète qui se termine par une réserve."""
    text = answer.lower().strip()
    return "ne permet pas de conclure" in text and len(text) < 120


async def generate_answers(engine: RAGEngine, items: list[dict], pause: float) -> list[dict]:
    engine.retrieve("échauffement")   # chargement des modèles, hors chronométrage
    rows = []
    for item in items:
        if rows and pause:
            await asyncio.sleep(pause)   # évite les 429 du plan gratuit, qui faussent la latence mesurée
        print(f"-> {item['id']} : {item['question']}")
        done = await engine.answer(item["question"])
        rows.append({
            "id": item["id"], "type": item["type"], "question": item["question"],
            "answer": done["answer"], "contexts": done["contexts"], "chunks": done["chunks"],
            "reference": item["ground_truth"], "timings": done["timings"],
        })
    return rows


def judge_components(embedder_spec: str | None):
    """LLM juge (même fournisseur que le moteur, via l'API compatible OpenAI) et embeddings bge-m3."""
    from langchain_core.embeddings import Embeddings
    from langchain_openai import ChatOpenAI
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper

    from rag_core.embeddings import load_embedder

    provider = (os.getenv("LLM_PROVIDER") or "mistral").lower()
    base_url, key_var, default_model = PROVIDERS[provider]
    model = os.getenv("JUDGE_MODEL") or os.getenv("LLM_MODEL") or default_model
    llm = ChatOpenAI(model=model, base_url=os.getenv("LLM_BASE_URL") or base_url,
                     api_key=os.getenv(key_var, "") if key_var else "ollama",
                     temperature=0, max_retries=6, timeout=120)

    embedder = load_embedder(embedder_spec)

    class _Embeddings(Embeddings):
        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return embedder.encode(texts)

        def embed_query(self, text: str) -> list[float]:
            return embedder.encode([text])[0]

    # bypass_n : Groq (et d'autres API compatibles) refusent n > 1 ; Ragas fait alors n appels séparés.
    return LangchainLLMWrapper(llm, bypass_n=True), LangchainEmbeddingsWrapper(_Embeddings()), f"{provider}/{model}"


def run_ragas(rows: list[dict], max_workers: int, embedder_spec: str | None) -> tuple[list[dict], str]:
    from ragas import EvaluationDataset, RunConfig, evaluate
    from ragas.metrics import Faithfulness, LLMContextRecall, ResponseRelevancy

    llm, embeddings, judge = judge_components(embedder_spec)
    dataset = EvaluationDataset.from_list([
        {"user_input": r["question"], "response": r["answer"], "retrieved_contexts": r["contexts"] or [""],
         "reference": r["reference"]}
        for r in rows
    ])
    result = evaluate(
        dataset,
        metrics=[Faithfulness(), ResponseRelevancy(), LLMContextRecall()],
        llm=llm, embeddings=embeddings,
        run_config=RunConfig(max_workers=max_workers, timeout=180, max_retries=10, max_wait=60),
        show_progress=True,
    )
    frame = result.to_pandas()
    scores = []
    for _, rec in frame.iterrows():
        scores.append({m: (None if rec.get(m) is None or (isinstance(rec.get(m), float) and math.isnan(rec.get(m)))
                           else round(float(rec.get(m)), 3)) for m in METRICS})
    return scores, judge


def mean(values: list) -> float | None:
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), 3) if vals else None


def main() -> int:
    parser = argparse.ArgumentParser(description="Évaluation Ragas du moteur RAG hybride.")
    parser.add_argument("--golden", type=Path, default=ROOT / "data" / "benchmark_golden.json")
    parser.add_argument("--answers", type=Path, default=ROOT / "docs" / "eval_answers.json")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "eval_ragas.json")
    parser.add_argument("--limit", type=int, default=None, help="nombre de questions (défaut : toutes)")
    parser.add_argument("--reuse-answers", action="store_true", help="ne régénère pas les réponses")
    parser.add_argument("--max-workers", type=int, default=1, help="appels simultanés au juge (1 en plan gratuit : Groq/Mistral limitent le débit)")
    parser.add_argument("--pause", type=float, default=5.0, help="pause entre deux questions, en secondes")
    parser.add_argument("--embedder", default=None)
    parser.add_argument("--reranker", default=None)
    parser.add_argument("--url", default=None)
    args = parser.parse_args()
    _load_dotenv()

    items = load_golden(args.golden)[: args.limit]
    if args.reuse_answers and args.answers.exists():
        rows = json.loads(args.answers.read_text(encoding="utf-8"))
        print(f"Réponses réutilisées : {args.answers} ({len(rows)})")
    else:
        engine = RAGEngine.from_env(url=args.url, embedder=args.embedder, reranker=args.reranker)
        rows = asyncio.run(generate_answers(engine, items, args.pause))
        args.answers.parent.mkdir(parents=True, exist_ok=True)
        args.answers.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Réponses écrites : {args.answers}")

    in_corpus = [r for r in rows if r["type"] != "hors_corpus"]
    out_corpus = [r for r in rows if r["type"] == "hors_corpus"]
    print(f"\nRagas sur {len(in_corpus)} questions (juge LLM, cela prend quelques minutes)...")
    scores, judge = run_ragas(in_corpus, args.max_workers, args.embedder) if in_corpus else ([], "")

    report_rows = []
    for row, score in zip(in_corpus, scores):
        report_rows.append({"id": row["id"], "question": row["question"], **score,
                            "latency_first_token_ms": round(row["timings"].get("first_token_e2e_ms", 0)),
                            "latency_total_ms": round(row["timings"].get("total_ms", 0))})
    refusals = [{"id": r["id"], "question": r["question"], "refused": is_refusal(r["answer"]), "answer": r["answer"]}
                for r in out_corpus]
    timing_keys = ("encode_ms", "dense_ms", "sparse_ms", "rrf_ms", "rerank_ms", "ttft_ms", "first_token_e2e_ms")
    report = {
        "judge": judge,
        "n_ragas": len(report_rows),
        "rows": report_rows,
        "means": {m: mean([r[m] for r in report_rows]) for m in METRICS},
        "refusals": refusals,
        # médiane : moins sensible aux attentes ponctuelles dues aux limites de débit
        "latency_mean_ms": {k: round(statistics.median(r["timings"].get(k, 0) for r in rows), 1) for k in timing_keys} if rows else {},
        "unwanted_refusals": [r["id"] for r in in_corpus if is_refusal(r["answer"])],
    }
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + "=" * 78)
    print(f"{'ID':<5}{'Faithfulness':>14}{'Relevancy':>12}{'Ctx recall':>12}{'1er mot (ms)':>14}")
    print("=" * 78)
    fmt = lambda v: "n/a" if v is None else f"{v:.2f}"  # noqa: E731
    for r in report_rows:
        print(f"{r['id']:<5}{fmt(r['faithfulness']):>14}{fmt(r['answer_relevancy']):>12}"
              f"{fmt(r['context_recall']):>12}{r['latency_first_token_ms']:>14}")
    m = report["means"]
    print("=" * 78)
    print(f"{'Moy.':<5}{fmt(m['faithfulness']):>14}{fmt(m['answer_relevancy']):>12}{fmt(m['context_recall']):>12}")
    for r in refusals:
        print(f"Hors corpus {r['id']} : {'refus correct' if r['refused'] else 'PAS de refus (à analyser)'}")
    if report["unwanted_refusals"]:
        print(f"Refus alors que la réponse est dans le corpus : {', '.join(report['unwanted_refusals'])}")
    print(f"\nRésultats : {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
