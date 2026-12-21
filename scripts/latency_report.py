"""Rapport de latence à partir des traces (logs/traces.jsonl) : TTFT, durée totale et chaque étape, p50 / p95.

    python scripts/latency_report.py                       # toutes les traces
    python scripts/latency_report.py --last 50             # les 50 dernières
    python scripts/latency_report.py --since 2026-12-19    # depuis une date (heure locale du PC)
    python scripts/latency_report.py --markdown docs/latence.md

Les chiffres sont séparés : réponses calculées (cache manqué) et réponses servies par le cache.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.observability import STEP_NAMES, TARGETS, aggregate  # noqa: E402

LABELS = {
    "cache_lookup": "recherche dans le cache",
    "embedding": "embedding de la question",
    "retrieval": "recherche dense + BM25 + RRF",
    "rerank": "reranking Cross-Encoder",
    "sql_generation": "génération du SQL (LLM)",
    "sql_execution": "exécution SQL (PostgreSQL)",
    "synthesis": "rédaction de la réponse (LLM)",
}


def load(path: Path, last: int | None, since: str | None) -> list[dict[str, Any]]:
    if not path.exists():
        raise SystemExit(f"{path} introuvable : posez d'abord des questions au copilote (API lancée).")
    traces = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if since:
        start = datetime.fromisoformat(since).timestamp()
        traces = [t for t in traces if float(t.get("started_at") or 0) >= start]
    return traces[-last:] if last else traces


def fmt(value: Any) -> str:
    if value is None:
        return "—"
    number = float(value)
    text = f"{number:,.1f}" if abs(number) < 10 else f"{number:,.0f}"
    return text.replace(",", " ").replace(".", ",")


def render(agg: dict[str, Any]) -> str:
    lines = [
        f"Traces : {agg['requests']} (ok {agg['ok']}, erreurs {agg['errors']}, arrêtées {agg['cancelled']}) ; "
        f"taux de réponses servies par le cache : {fmt((agg['cache_hit_rate'] or 0) * 100)} %",
        "",
        "| Mesure (ms) | p50 | p95 | n |",
        "| --- | ---: | ---: | ---: |",
    ]
    rows = [
        ("TTFT, toutes réponses", agg["ttft_ms"]),
        ("TTFT, réponses calculées", agg["ttft_ms_misses"]),
        ("TTFT, réponses du cache", agg["ttft_ms_hits"]),
        ("Durée totale, toutes réponses", agg["total_ms"]),
        ("Durée totale, réponses calculées", agg["total_ms_misses"]),
    ]
    rows += [(f"Étape : {LABELS[name]}", agg["steps"][name]) for name in STEP_NAMES]
    for label, stats in rows:
        lines.append(f"| {label} | {fmt(stats['p50'])} | {fmt(stats['p95'])} | {stats['n']} |")
    tokens = agg["tokens"]
    lines += [
        "",
        f"Jetons (ESTIMÉS, caractères / 4) : entrée {fmt(tokens['input'])}, sortie {fmt(tokens['output'])} ; "
        f"coût estimé {agg['cost_usd']:.4f} $ (prix du .env par million de jetons : entrée "
        f"{agg['price_per_mtok']['input']} $, sortie {agg['price_per_mtok']['output']} $).",
        f"Cibles : TTFT < {fmt(TARGETS['ttft_ms'])} ms -> {verdict(agg['meets']['ttft_p50'])} (p50) ; "
        f"durée totale p95 < {fmt(TARGETS['total_p95_ms'])} ms -> {verdict(agg['meets']['total_p95'])}.",
    ]
    return "\n".join(lines)


def verdict(value: bool | None) -> str:
    return "non mesuré" if value is None else ("atteinte" if value else "PAS atteinte")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", default=str(ROOT / "logs" / "traces.jsonl"))
    parser.add_argument("--last", type=int)
    parser.add_argument("--since", help="AAAA-MM-JJ ou AAAA-MM-JJTHH:MM")
    parser.add_argument("--markdown", help="écrit aussi le tableau dans ce fichier")
    args = parser.parse_args()
    report = render(aggregate(load(Path(args.file), args.last, args.since)))
    print(report)
    if args.markdown:
        Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown).write_text(report + "\n", encoding="utf-8")
        print(f"\n[OK] écrit dans {args.markdown}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
