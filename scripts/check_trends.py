"""Vérifie les hausses (US-17) contre des requêtes de référence écrites à la main (critère « vérifiable »).

Pour chaque cas, deux calculs indépendants :
  - le service (requête avec fonctions de fenêtre RANK/SUM OVER, celle que voit l'utilisatrice) ;
  - une requête de référence simple (GROUP BY + FILTER, sans fenêtre), puis croissance et classement en Python.
Le script compare les libellés du classement, les unités et les croissances. Aucun LLM.

    python scripts/check_trends.py                 # écrit docs/check_trends.json
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.analytics.common import AXES, Window, compare_windows  # noqa: E402
from app.services.analytics.service import DEFAULT_MIN_UNITS, AnalyticsService  # noqa: E402
from app.services.analytics.trends import Direction  # noqa: E402

CASES: list[tuple[str, str, Direction]] = [
    ("couleur", "mois", "hausse"),
    ("categorie", "semaine", "hausse"),
    ("article", "28j", "hausse"),
    ("rayon", "trimestre", "baisse"),
    ("couleur", "jour", "hausse"),
    ("canal", "mois", "hausse"),
]

REFERENCE_LABEL = {
    "article": "a.prod_name || ' (' || a.article_id || ')'",
    "couleur": "a.colour_group_name",
    "categorie": "a.product_type_name",
    "rayon": "a.department_name",
    "canal": "c.channel_label",
}


def reference_sql(axis: str, prev: Window, cur: Window) -> str:
    join = " JOIN dim_channel c ON c.channel_id = s.channel_id" if axis == "canal" else ""
    return (
        f"SELECT {REFERENCE_LABEL[axis]} AS libelle,\n"
        f"       COALESCE(SUM(s.quantity) FILTER (WHERE s.date_key BETWEEN {prev.start_key} AND {prev.end_key}), 0),\n"
        f"       COALESCE(SUM(s.quantity) FILTER (WHERE s.date_key BETWEEN {cur.start_key} AND {cur.end_key}), 0)\n"
        f"FROM fact_sales s JOIN dim_article a ON a.article_id = s.article_id{join}\n"
        f"WHERE s.date_key BETWEEN {prev.start_key} AND {cur.end_key}\nGROUP BY 1"
    )


def reference_ranking(
    rows: list[list[Any]], prev: Window, cur: Window, direction: str, min_units: int, top_n: int
) -> list[tuple[str, int, int, float]]:
    out = []
    for label, before, after in rows:
        before, after = int(before), int(after)
        if before < min_units:
            continue
        growth = round(100.0 * (after / cur.days - before / prev.days) / (before / prev.days), 1)
        if (growth > 0) if direction == "hausse" else (growth < 0):
            out.append((str(label), before, after, growth))
    out.sort(key=lambda r: ((-r[3] if direction == "hausse" else r[3]), -r[2], r[0]))
    return out[:top_n]


def compare(service_rows: list[Any], reference: list[tuple[str, int, int, float]]) -> list[str]:
    problems = []
    if len(service_rows) != len(reference):
        problems.append(f"{len(service_rows)} lignes contre {len(reference)} attendues")
    for got, exp in zip(service_rows, reference):
        if (got.label, got.units_before, got.units_after) != exp[:3]:
            problems.append(f"{got.label} {got.units_before}->{got.units_after} != {exp[0]} {exp[1]}->{exp[2]}")
        elif got.growth_pct is None or abs(got.growth_pct - exp[3]) > 0.11:
            problems.append(f"{got.label} : croissance {got.growth_pct} != {exp[3]}")
    return problems


async def main() -> int:  # pragma: no cover - nécessite PostgreSQL
    from app.services.analytics.common import ReadOnlyExecutor

    service = AnalyticsService(ReadOnlyExecutor())
    last = await service.last_date()
    report = []
    for axis, granularity, direction in CASES:
        result = await service.trends(axis, granularity, direction, top_n=10)
        prev, cur = compare_windows(granularity, last)
        _, rows = await service.executor.run(reference_sql(axis, prev, cur))
        ref = reference_ranking(rows, prev, cur, direction, DEFAULT_MIN_UNITS[granularity], 10)
        problems = compare(result.rows, ref)
        report.append(
            {
                "axis": axis,
                "granularity": granularity,
                "direction": direction,
                "ok": not problems,
                "rows": len(result.rows),
                "problems": problems,
                "top3": [r.label for r in result.rows[:3]],
            }
        )
        print(
            f"{'OK ' if not problems else 'ÉCART'} {AXES[axis].plural:<22} {granularity:<10} {direction:<7} "
            f"{len(result.rows):>3} lignes  top : {', '.join(r.label for r in result.rows[:3])}"
        )
        for p in problems[:5]:
            print("      ", p)
    ok = sum(1 for r in report if r["ok"])
    out = ROOT / "docs" / "check_trends.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(
        json.dumps(
            {"reference_date": last.isoformat(), "cases": len(report), "ok": ok, "results": report},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n{ok}/{len(report)} classements identiques à la référence -> {out.relative_to(ROOT)}")
    return 0 if ok == len(report) else 1


if __name__ == "__main__":  # pragma: no cover
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=True)
    except ImportError:
        pass
    sys.exit(asyncio.run(main()))
