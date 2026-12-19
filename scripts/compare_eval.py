"""Compare deux évaluations Text-to-SQL (avant / après) : preuve chiffrée d'une amélioration (anti-vibe-check).

    python scripts/compare_eval.py docs/eval_text2sql_avant.json docs/eval_text2sql.json

Affiche les métriques côte à côte et les questions qui changent (gagnées / perdues). Aucun appel réseau.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

METRICS = [
    ("execution_accuracy", "Exactitude stricte"),
    ("execution_accuracy_tolerant", "Exactitude tolérante"),
    ("questions_with_rejection", "Questions avec SQL refusé"),
    ("sql_rejections_total", "SQL refusés (total)"),
    ("errors", "Questions finies en erreur"),
    ("answers_with_db_jargon", "Réponses avec mots de la base (CA, colonnes...)"),
    ("planner_share", "Part des questions servies par le moteur d'analyse"),
    ("ttft_ms_median", "TTFT médian (ms)"),
    ("total_ms_median", "Durée médiane (ms)"),
    ("total_ms_p95", "Durée P95 (ms)"),
]


def recount(results: list[dict]) -> dict:
    """Recalcule les compteurs absents d'une ancienne évaluation (script d'avant le 17/12)."""
    return {
        "questions_with_rejection": sum(1 for r in results if r.get("rejections")),
        "sql_rejections_total": sum(r.get("rejections", 0) for r in results),
        "errors": sum(1 for r in results if r.get("error")),
    }


def same_jargon_rule(results: list[dict]) -> dict:
    """Mots de la base dans les réponses, recomptés avec la MÊME règle (glossaire actuel) pour AVANT et APRÈS."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from app.services.glossary import leaked_terms
    except ImportError:
        return {}
    answered = [r for r in results if r.get("answer")]
    return {
        "answers_with_db_jargon": sum(1 for r in answered if leaked_terms(r["answer"])),
        "answers_checked": len(answered),
    }


def load(path: str) -> tuple[dict, dict[str, dict]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    summary = {**recount(data["results"]), **data["summary"], **same_jargon_rule(data["results"])}
    return summary, {r["id"]: r for r in data["results"]}


def ok(result: dict | None, tolerant: bool) -> bool | None:
    if result is None:
        return None
    return bool(result.get("correct_tolerant", result["correct"]) if tolerant else result["correct"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("before")
    parser.add_argument("after")
    args = parser.parse_args()
    s_before, r_before = load(args.before)
    s_after, r_after = load(args.after)
    for name, summary, results in (("AVANT", s_before, r_before), ("APRÈS", s_after, r_after)):
        if "execution_accuracy_tolerant" not in summary:
            print(
                f"ATTENTION : le fichier {name} a été écrit par l'ANCIEN eval_text2sql.py (avant le 17/12) : "
                "ce n'est pas la mesure du jour. Relance l'évaluation."
            )
        if len(results) < max(len(r_before), len(r_after)):
            print(f"ATTENTION : le fichier {name} n'a que {len(results)} questions (évaluation interrompue ?).")

    print(f"{'Métrique':32} {'Avant':>10} {'Après':>10}")
    for key, label in METRICS:
        print(f"{label:32} {str(s_before.get(key, '-')):>10} {str(s_after.get(key, '-')):>10}")
    common = sorted(set(r_before) & set(r_after))
    print(f"\nQuestions communes : {len(common)}")
    for tolerant in (False, True):
        name = "tolérant" if tolerant else "strict"
        won = [i for i in common if not ok(r_before[i], tolerant) and ok(r_after[i], tolerant)]
        lost = [i for i in common if ok(r_before[i], tolerant) and not ok(r_after[i], tolerant)]
        n_before = sum(bool(ok(r_before[i], tolerant)) for i in common)
        n_after = sum(bool(ok(r_after[i], tolerant)) for i in common)
        print(
            f"[{name}] {n_before}/{len(common)} -> {n_after}/{len(common)} ; gagnées : {', '.join(won) or '-'} ; "
            f"perdues : {', '.join(lost) or '-'}"
        )
    only_after = sorted(set(r_after) - set(r_before))
    if only_after:
        ok_after = [i for i in only_after if ok(r_after[i], True)]
        print(
            f"Questions nouvelles (après seulement) : {len(ok_after)}/{len(only_after)} justes "
            f"({', '.join(only_after)})"
        )
    lost_any = [i for i in common if ok(r_before[i], True) and not ok(r_after[i], True)]
    for i in lost_any:
        print(
            f"\n{i} PERDUE : {r_after[i]['question']}\n  avant : {r_before[i].get('generated_sql')}\n"
            f"  après : {r_after[i].get('generated_sql')}\n  erreur : {r_after[i].get('error')}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
