"""Évaluation continue (US-11) : Ragas + execution accuracy + contrôles des analyses, avec historique et seuils.

Une exécution = une ligne ajoutée à docs/eval_history.jsonl et le tableau docs/EVAL_CONTINUE.md régénéré.

    python scripts/eval_continu.py --run-all          # lance les évaluations puis consigne (API lancée, .env rempli)
    python scripts/eval_continu.py                    # consigne seulement les derniers rapports déjà produits
    python scripts/eval_continu.py --gate             # CI : vérifie la dernière ligne de l'historique (aucun LLM)

Sources lues (produites par les scripts existants) :
    docs/eval_text2sql.json       scripts/eval_text2sql.py     execution accuracy (stricte et tolérante)
    docs/eval_ragas.json          scripts/evaluate_ragas.py    Faithfulness, Answer Relevancy, Context Recall
    docs/backtest_prevision.json  scripts/backtest_forecast.py MAE prévision contre base naïve (US-21)
    docs/check_trends.json        scripts/check_trends.py      hausses identiques à la référence (US-17)

Périodicité : tâche planifiée Windows (hebdomadaire) qui lance --run-all, voir GUIDE_ANALYSES_BI.md étape 8.
La CI GitHub ne peut pas joindre votre base ni le LLM : elle fait --gate (seuils + fraîcheur de la dernière mesure).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
HISTORY = DOCS / "eval_history.jsonl"
REPORT_MD = DOCS / "EVAL_CONTINUE.md"

# Seuils (modifiables par variables d'environnement) : US-15 impose 80 % d'execution accuracy.
# Le seuil porte sur l'exactitude TOLÉRANTE : mêmes lignes et mêmes valeurs que la référence, colonnes ajoutées
# acceptées (part en %, variation, libellé du mois). La stricte (colonnes identiques) reste mesurée et affichée :
# mesuré le 22/12, ses 20 écarts étaient tous des colonnes en plus, aucune valeur fausse.
THRESHOLDS: dict[str, float] = {
    "execution_accuracy_tolerant": float(os.getenv("EVAL_MIN_EXEC_ACCURACY", "0.80")),
    "faithfulness": float(os.getenv("EVAL_MIN_FAITHFULNESS", "0.80")),
    "answer_relevancy": float(os.getenv("EVAL_MIN_ANSWER_RELEVANCY", "0.70")),
}
MAX_DROP = float(os.getenv("EVAL_MAX_DROP", "0.05"))  # baisse tolérée d'une mesure à l'autre (5 points)
MAX_AGE_DAYS = int(os.getenv("EVAL_MAX_AGE_DAYS", "14"))
COLUMNS = (
    ("execution_accuracy", "Exec. acc."),
    ("execution_accuracy_tolerant", "Exec. acc. tolérante"),
    ("faithfulness", "Faithfulness"),
    ("answer_relevancy", "Answer relevancy"),
    ("context_recall", "Context recall"),
    ("forecast_gain_vs_naive_pct", "Gain prévision vs naïve (%)"),
    ("trends_checks_ok", "Hausses = référence"),
)


def _load(path: Path, since: float | None = None) -> dict[str, Any] | None:
    """Rapport JSON ; None s'il manque, est illisible, ou date d'avant `since` (rapport périmé d'un ancien run)."""
    try:
        if since is not None and path.stat().st_mtime < since:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def extract_metrics(
    text2sql: dict[str, Any] | None,
    ragas: dict[str, Any] | None,
    backtest: dict[str, Any] | None,
    trends: dict[str, Any] | None,
) -> dict[str, Any]:
    """Rassemble les chiffres des rapports existants (None si un rapport manque)."""
    m: dict[str, Any] = {k: None for k, _ in COLUMNS}
    if text2sql:
        s = text2sql.get("summary", {})
        m["execution_accuracy"] = s.get("execution_accuracy")
        m["execution_accuracy_tolerant"] = s.get("execution_accuracy_tolerant")
        m["text2sql_questions"] = s.get("questions")
        m["ttft_ms_median"] = s.get("ttft_ms_median")
    if ragas:
        means = ragas.get("means", {})
        for key in ("faithfulness", "answer_relevancy", "context_recall"):
            value = means.get(key)
            m[key] = round(float(value), 3) if isinstance(value, int | float) else None
        m["ragas_questions"] = ragas.get("n_ragas")
        m["ragas_judge"] = ragas.get("judge")
    if backtest:
        levels = backtest.get("levels", [])
        gains = [lvl.get("improvement_vs_naive_pct") for lvl in levels if lvl.get("level") == "articles"]
        m["forecast_gain_vs_naive_pct"] = gains[0] if gains else None
        m["forecast_beats_naive"] = backtest.get("all_levels_beat_naive")
    if trends:
        m["trends_checks_ok"] = f"{trends.get('ok')}/{trends.get('cases')}"
    return m


def check(entry: dict[str, Any], previous: dict[str, Any] | None) -> list[str]:
    """Problèmes bloquants : seuil non atteint, régression de plus de MAX_DROP, prévision battue par la naïve."""
    problems = []
    for key, minimum in THRESHOLDS.items():
        value = entry.get(key)
        if isinstance(value, int | float) and value < minimum:
            problems.append(f"{key} = {value:.3f} < seuil {minimum:.2f}")
        prev_value = previous.get(key) if previous else None
        if isinstance(value, int | float) and isinstance(prev_value, int | float) and prev_value - value > MAX_DROP:
            problems.append(f"{key} baisse de {prev_value:.3f} à {value:.3f} (> {MAX_DROP:.2f})")
    if entry.get("forecast_beats_naive") is False:
        problems.append("la prévision ne bat plus la base naïve à tous les niveaux")
    ok_cases = str(entry.get("trends_checks_ok") or "")
    if ok_cases and ok_cases.split("/")[0] != ok_cases.split("/")[-1]:
        problems.append(f"hausses différentes de la référence ({ok_cases})")
    return problems


def read_history(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or HISTORY
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def fmt(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.3f}".replace(".", ",") if value <= 1 else f"{value:.1f}".replace(".", ",")
    return str(value)


def render_markdown(entries: list[dict[str, Any]]) -> str:
    head = "| Date | Commit | " + " | ".join(label for _, label in COLUMNS) + " | Statut |"
    sep = "|" + "---|" * (len(COLUMNS) + 3)
    rows = [
        f"| {e['date'][:16].replace('T', ' ')} | {e.get('commit') or 'n/a'} | "
        + " | ".join(fmt(e.get(k)) for k, _ in COLUMNS)
        + f" | {'OK' if not e.get('problems') else 'À VOIR : ' + '; '.join(e['problems'])} |"
        for e in reversed(entries)
    ]
    thresholds = ", ".join(f"{k} ≥ {v:.2f}" for k, v in THRESHOLDS.items())
    return "\n".join(
        [
            "# Évaluation continue (US-11)",
            "",
            f"Généré par `scripts/eval_continu.py`. Seuils : {thresholds} ; baisse tolérée {MAX_DROP:.2f}.",
            "Chiffres mesurés sur la machine de l'équipe (golden du dépôt) : aucun n'est recopié ni estimé.",
            "",
            head,
            sep,
            *rows,
            "",
        ]
    )


def git_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def run_step(args: list[str]) -> bool:  # pragma: no cover - lance les vrais scripts
    print(f"\n=== {' '.join(args)}")
    return subprocess.run([sys.executable, *args], cwd=ROOT).returncode == 0


def gate(entries: list[dict[str, Any]], today: dt.date) -> tuple[int, str]:
    """Contrôle de CI, sans LLM ni base : dernière mesure présente, récente et sans problème."""
    if not entries:
        return 0, "Aucune mesure dans docs/eval_history.jsonl : rien à vérifier (lancer eval_continu.py --run-all)."
    last = entries[-1]
    age = (today - dt.date.fromisoformat(last["date"][:10])).days
    problems = list(last.get("problems") or [])
    if age > MAX_AGE_DAYS:
        problems.append(f"dernière mesure vieille de {age} jours (> {MAX_AGE_DAYS})")
    if problems:
        return 1, "Évaluation continue en échec : " + " ; ".join(problems)
    return 0, f"Évaluation continue OK (mesure du {last['date'][:10]}, commit {last.get('commit') or 'n/a'})."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run-all", action="store_true", help="lance les 4 évaluations avant de consigner")
    parser.add_argument("--skip-ragas", action="store_true", help="avec --run-all : sans Ragas (quota du juge)")
    parser.add_argument("--gate", action="store_true", help="CI : vérifie la dernière mesure de l'historique")
    args = parser.parse_args(argv)

    if args.gate:
        code, message = gate(read_history(), dt.date.today())
        print(message)
        return code

    since: float | None = None
    failed: list[str] = []
    if args.run_all:  # pragma: no cover - nécessite API, base et LLM
        since = time.time() - 1
        steps = [
            ["scripts/check_trends.py"],
            ["scripts/backtest_forecast.py"],
            ["scripts/eval_text2sql.py", "--pause", "3"],
        ]
        if not args.skip_ragas:
            steps.append(["scripts/evaluate_ragas.py", "--max-workers", "1"])
        for step in steps:
            if not run_step(step) and step[0] == "scripts/eval_text2sql.py":
                failed.append(
                    "execution accuracy NON mesurée (eval_text2sql.py en échec : API lancée, route POST /sql ?)"
                )

    entry = {
        "date": dt.datetime.now().isoformat(timespec="seconds"),
        "commit": git_commit(),
        **extract_metrics(
            _load(DOCS / "eval_text2sql.json", since),
            _load(DOCS / "eval_ragas.json", since),
            _load(DOCS / "backtest_prevision.json", since),
            _load(DOCS / "check_trends.json", since),
        ),
    }
    history = read_history()
    entry["problems"] = failed + check(entry, history[-1] if history else None)
    DOCS.mkdir(exist_ok=True)
    with HISTORY.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    REPORT_MD.write_text(render_markdown([*history, entry]), encoding="utf-8")
    print("\n" + " | ".join(f"{label} {fmt(entry.get(k))}" for k, label in COLUMNS))
    print("OK" if not entry["problems"] else "À VOIR : " + " ; ".join(entry["problems"]))
    print(f"Historique : {HISTORY.relative_to(ROOT)} ; tableau : {REPORT_MD.relative_to(ROOT)}")
    return 0 if not entry["problems"] else 1


if __name__ == "__main__":
    sys.exit(main())
