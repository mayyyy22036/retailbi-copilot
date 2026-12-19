"""Backtest de la prévision (US-21) : MAE du modèle contre la base naïve, sur les dernières semaines réelles masquées.

Trois niveaux, sur l'historique quotidien lu avec le rôle en lecture seule :
    total        les ventes de tout l'échantillon (1 série)
    catégories   chaque type de produit ayant vendu au moins --min-units unités sur l'historique
    articles     les articles suivis en stock (ceux des alertes, US-16)
Pour chaque pli (4 par défaut), les 7 jours suivants sont masqués, prévus à partir du passé seul, puis comparés.

    python scripts/backtest_forecast.py                       # écrit docs/backtest_prevision.json
    python scripts/backtest_forecast.py --folds 8 --horizon 7 --history-days 364

Critère d'acceptation : MAE du modèle < MAE de la base naïve (semaine précédente répétée) à chaque niveau.
Les chiffres viennent de VOTRE base : ne jamais les recopier d'ailleurs.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.analytics.common import date_key, fr_number  # noqa: E402
from app.services.analytics.forecast import BacktestReport, backtest  # noqa: E402
from app.services.analytics.stock_alerts import dense_matrix  # noqa: E402

LEVEL_SQL = {
    "total": "SELECT 0, s.date_key, SUM(s.quantity) FROM fact_sales s WHERE s.date_key BETWEEN {a} AND {b} GROUP BY 2",
    "catégories": (
        "SELECT a.product_type_name, s.date_key, SUM(s.quantity) FROM fact_sales s "
        "JOIN dim_article a ON a.article_id = s.article_id WHERE s.date_key BETWEEN {a} AND {b} GROUP BY 1, 2"
    ),
    "articles": (
        "SELECT s.article_id, s.date_key, SUM(s.quantity) FROM fact_sales s WHERE s.date_key BETWEEN {a} AND {b} "
        "AND s.article_id IN (SELECT DISTINCT article_id FROM fact_stock) GROUP BY 1, 2"
    ),
}


def print_table(reports: list[BacktestReport]) -> None:
    print(
        f"\n{'Niveau':<12}{'Séries':>7}{'MAE modèle':>13}{'MAE naïve':>12}{'MAE moy. 28 j':>15}{'Gain':>9}{'Séries gagnées':>16}"
    )
    for r in reports:
        print(
            f"{r.level:<12}{r.n_series:>7}{fr_number(r.mae['modele'], 3):>13}"
            f"{fr_number(r.mae['naive_semaine_precedente'], 3):>12}{fr_number(r.mae['moyenne_mobile_28j'], 3):>15}"
            f"{fr_number(r.improvement_vs_naive_pct, 1) + ' %':>9}{fr_number(r.wins_vs_naive_pct, 0) + ' %':>16}"
        )


async def main(args: argparse.Namespace) -> int:  # pragma: no cover - nécessite PostgreSQL
    from app.services.analytics.common import ReadOnlyExecutor

    executor = ReadOnlyExecutor(max_rows=2_000_000)
    _, rows = await executor.run("SELECT max(date_key) FROM fact_sales")
    last = dt.date(rows[0][0] // 10000, rows[0][0] // 100 % 100, rows[0][0] % 100)
    start = last - dt.timedelta(days=args.history_days - 1)
    reports, t0 = [], time.perf_counter()
    for level, template in LEVEL_SQL.items():
        _, data = await executor.run(template.format(a=date_key(start), b=date_key(last)))
        totals: dict[object, float] = {}
        for key, _, units in data:
            totals[key] = totals.get(key, 0.0) + float(units)
        keys = [k for k, v in totals.items() if v >= args.min_units]
        pos = {k: i for i, k in enumerate(keys)}
        coded = [[pos[k], d, u] for k, d, u in data if k in pos]
        matrix = dense_matrix(coded, list(range(len(keys))), start, last)
        reports.append(backtest(matrix, args.horizon, args.folds, level))
    print_table(reports)
    ok = all(r.beats_naive for r in reports)
    out = ROOT / "docs" / "backtest_prevision.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "reference_date": last.isoformat(),
                "history_days": args.history_days,
                "folds": args.folds,
                "horizon_days": args.horizon,
                "all_levels_beat_naive": ok,
                "duration_s": round(time.perf_counter() - t0, 2),
                "levels": [r.to_dict() for r in reports],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"\n{'Critère atteint' if ok else 'Critère NON atteint'} : MAE modèle < MAE naïve à tous les niveaux "
        f"-> {out.relative_to(ROOT)}"
    )
    return 0 if ok else 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--folds", type=int, default=4)
    p.add_argument("--horizon", type=int, default=7)
    p.add_argument("--history-days", type=int, default=182)
    p.add_argument("--min-units", type=int, default=50, help="volume minimal d'une série sur l'historique")
    return p.parse_args(argv)


if __name__ == "__main__":  # pragma: no cover
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=True)
    except ImportError:
        pass
    sys.exit(asyncio.run(main(parse_args())))
