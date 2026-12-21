"""Calibrage du cache sémantique (US-10) avec le VRAI modèle d'embedding (bge-m3) : seuil et garde-fou BI.

    python scripts/bench_cache.py
    python scripts/bench_cache.py --markdown docs/bench_cache.md

Pour chaque paire de data/cache_pairs.json : cosinus des deux questions et signature BI. Puis, pour plusieurs
seuils : paires identiques servies par le cache (rappel) et pièges servis à tort (faux positifs), avec et sans
le garde-fou de signature. Mesure aussi le temps d'encodage d'une question (ce que coûte un « hit » sémantique).
Rien n'est envoyé à un LLM ; Redis n'est pas nécessaire.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "src"):
    sys.path.insert(0, str(path))

from app.services.semantic_cache import cosine, question_signature, to_unit_vector  # noqa: E402

THRESHOLDS = (0.85, 0.90, 0.93, 0.95, 0.97)


def load_embedder() -> Any:
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=True)
    except ImportError:
        pass
    from rag_core.embeddings import load_embedder as load

    return load(None)


def table(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| Seuil | Rappel (paires identiques servies) | Faux positifs SANS garde-fou | Faux positifs AVEC garde-fou |",
        "| ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        lines.append(
            f"| {r['threshold']:.2f} | {r['recall']}/{r['n_same']} | {r['fp_raw']}/{r['n_traps']} | "
            f"{r['fp_guard']}/{r['n_traps']} |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", default=str(ROOT / "data" / "cache_pairs.json"))
    parser.add_argument("--markdown")
    args = parser.parse_args()
    pairs = json.loads(Path(args.pairs).read_text(encoding="utf-8"))["pairs"]
    print("Chargement du modèle d'embedding (comme l'API)...")
    embedder = load_embedder()
    print(f"Modèle : {getattr(embedder, 'name', type(embedder).__name__)}\n")

    durations: list[float] = []

    def encode(text: str) -> list[float]:
        t0 = time.perf_counter()
        vec = to_unit_vector(embedder.encode([text])[0])
        durations.append((time.perf_counter() - t0) * 1000)
        return vec

    encode("échauffement du modèle")
    durations.clear()
    results = []
    for pair in pairs:
        sim = cosine(encode(pair["a"]), encode(pair["b"]))
        same_sig = question_signature(pair["a"]) == question_signature(pair["b"])
        results.append({**pair, "cosine": round(sim, 4), "same_signature": same_sig})
        flag = "=" if pair["same"] else "≠"
        print(
            f"{flag} cos {sim:.4f}  signature {'identique' if same_sig else 'différente':<10}  "
            f"{pair['a']}  |  {pair['b']}"
        )

    rows = []
    same = [r for r in results if r["same"]]
    traps = [r for r in results if not r["same"]]
    for thr in THRESHOLDS:
        rows.append(
            {
                "threshold": thr,
                "n_same": len(same),
                "n_traps": len(traps),
                "recall": sum(1 for r in same if r["cosine"] >= thr and r["same_signature"]),
                "fp_raw": sum(1 for r in traps if r["cosine"] >= thr),
                "fp_guard": sum(1 for r in traps if r["cosine"] >= thr and r["same_signature"]),
            }
        )
    report = [
        "",
        table(rows),
        "",
        f"Encodage d'une question : médiane {statistics.median(durations):.0f} ms, "
        f"max {max(durations):.0f} ms ({len(durations)} encodages, CPU).",
        "Une question identique (après normalisation) est servie SANS encodage (recherche exacte, ~1 ms + réseau).",
        f"Paires : {len(same)} identiques, {len(traps)} pièges (data/cache_pairs.json, rédigées à la main).",
    ]
    text = "\n".join(report)
    print(text)
    if args.markdown:
        out = Path(args.markdown)
        out.parent.mkdir(parents=True, exist_ok=True)
        detail = "\n".join(
            f"| {'=' if r['same'] else '≠'} | {r['cosine']:.4f} | {'oui' if r['same_signature'] else 'non'} | "
            f"{r['a']} | {r['b']} |"
            for r in results
        )
        out.write_text(
            text
            + "\n\n| | cosinus | même signature | question A | question B |\n| --- | ---: | --- | --- | --- |\n"
            + detail
            + "\n",
            encoding="utf-8",
        )
        print(f"\n[OK] écrit dans {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
