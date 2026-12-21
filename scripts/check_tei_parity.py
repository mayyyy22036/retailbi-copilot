"""Preuve chiffrée (séance 7) : les modèles servis par TEI donnent les MÊMES résultats que sentence-transformers.

    docker compose -f docker-compose.prod.yml up -d embedder reranker
    python scripts/check_tei_parity.py                       # golden RAG : data/benchmark_golden.json
    python scripts/check_tei_parity.py --markdown docs/parite_tei.md

Pour chaque question du golden :
  - embedding bge-m3 : cosinus entre le vecteur sentence-transformers (local) et le vecteur TEI ;
  - reranker : écart absolu des scores sur les passages de référence + ordre du Top-5 identique ou non.
Seuils : cosinus min >= 0,999 et écart de score max <= 0,01. Si c'est le cas, la collection Qdrant déjà
indexée et la calibration de confiance restent valables sans ré-ingestion.
Besoin des modèles locaux (requirements-s3.txt), d'où un script et pas un test de la CI.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from app.services.rag_engine import CrossEncoderReranker, TeiReranker  # noqa: E402
from rag_core.embeddings import SentenceTransformerEmbedder, TeiEmbedder  # noqa: E402

COSINE_MIN = 0.999
SCORE_GAP_MAX = 0.01


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return dot / ((math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))) or 1.0)


def load_questions(path: Path, limit: int | None) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else data.get("questions", data.get("items", []))
    questions = [q.get("question") or q.get("query") for q in items if isinstance(q, dict)]
    return [q for q in questions if q][:limit]


def passages_from_corpus(limit: int) -> list[str]:
    texts = []
    for md in sorted((ROOT / "data" / "raw" / "corpus").glob("*.md")):
        texts.extend(p.strip() for p in md.read_text(encoding="utf-8").split("\n\n") if len(p.strip()) > 80)
    return texts[:limit]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--golden", type=Path, default=ROOT / "data" / "benchmark_golden.json")
    parser.add_argument("--embedder-url", default="http://127.0.0.1:8081")
    parser.add_argument("--reranker-url", default="http://127.0.0.1:8082")
    parser.add_argument("--embedding-model", default="BAAI/bge-m3")
    parser.add_argument("--reranker-model", default="BAAI/bge-reranker-base")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--markdown", type=Path, default=None)
    args = parser.parse_args()

    questions = load_questions(args.golden, args.limit)
    passages = passages_from_corpus(20)
    if not questions or not passages:
        sys.exit("Golden ou corpus vide")
    print(f"{len(questions)} questions, {len(passages)} passages ; chargement des modèles locaux...")

    local_emb, tei_emb = SentenceTransformerEmbedder(args.embedding_model), TeiEmbedder(args.embedder_url)
    cosines = [cosine(a, b) for a, b in zip(local_emb.encode(questions), tei_emb.encode(questions))]

    local_rr = CrossEncoderReranker(args.reranker_model, quantize=False)
    tei_rr = TeiReranker(args.reranker_url)
    gaps, same_top5 = [], 0
    for q in questions:
        pairs = [(q, p) for p in passages]
        a, b = local_rr.predict(pairs), tei_rr.predict(pairs)
        gaps.extend(abs(x - y) for x, y in zip(a, b))
        top = lambda s: sorted(range(len(s)), key=lambda i: -s[i])[:5]  # noqa: E731
        same_top5 += top(a) == top(b)

    ok = min(cosines) >= COSINE_MIN and max(gaps) <= SCORE_GAP_MAX
    lines = [
        "# Parité sentence-transformers / Text Embeddings Inference",
        "",
        f"Golden : `{args.golden.name}` ({len(questions)} questions), {len(passages)} passages du corpus par question.",
        "",
        "| Mesure | Valeur | Seuil |",
        "| --- | ---: | ---: |",
        f"| Cosinus embedding bge-m3, minimum | {min(cosines):.5f} | >= {COSINE_MIN} |",
        f"| Cosinus embedding bge-m3, moyenne | {sum(cosines) / len(cosines):.5f} | |",
        f"| Écart de score reranker, maximum | {max(gaps):.4f} | <= {SCORE_GAP_MAX} |",
        f"| Écart de score reranker, moyenne | {sum(gaps) / len(gaps):.4f} | |",
        f"| Top-5 du reranker identique | {same_top5}/{len(questions)} | |",
        "",
        f"Verdict : {'PARITÉ OK, pas de ré-ingestion nécessaire' if ok else 'ÉCART : ré-ingérer avec TEI et re-mesurer'}",
    ]
    print("\n".join(lines))
    if args.markdown:
        args.markdown.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
