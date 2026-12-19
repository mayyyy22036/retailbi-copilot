"""Requête PLANIFIÉE des alertes de rupture (US-16) : calcule les alertes et en garde une trace datée.

    python scripts/run_alerts.py                    # seuil du .env (ALERT_COVERAGE_DAYS, 7 jours par défaut)
    python scripts/run_alerts.py --threshold 10

Écrit docs/alertes/alertes_<date des données>.json et docs/alertes/derniere.json.
Planification sous Windows (tous les jours à 7 h, depuis la racine du dépôt, .venv compris) : voir
GUIDE_ANALYSES_BI.md, étape 7 (commande schtasks). L'API recalcule aussi les alertes toutes les 15 minutes
au plus (cache ALERTS_CACHE_SECONDS), et l'interface les affiche via GET /api/v1/alerts.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.analytics.service import AnalyticsService, alerts_matrix_stats  # noqa: E402


async def main(args: argparse.Namespace) -> int:  # pragma: no cover - nécessite PostgreSQL
    from app.services.analytics.common import ReadOnlyExecutor

    t0 = time.perf_counter()
    service = AnalyticsService(ReadOnlyExecutor(), cache_seconds=0)
    snap = await service.alerts(args.threshold, force=True)
    stats = alerts_matrix_stats(snap)
    body = {**snap.to_dict(), "stats": stats, "duration_s": round(time.perf_counter() - t0, 2)}
    folder = ROOT / "docs" / "alertes"
    folder.mkdir(parents=True, exist_ok=True)
    for name in (f"alertes_{snap.ref.isoformat()}.json", "derniere.json"):
        (folder / name).write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"{stats['alerts']} alertes sur {stats['tracked']} articles suivis au {stats['reference_date']} "
        f"(rupture {stats['rupture']}, critique {stats['critique']}, alerte {stats['alerte']}), "
        f"seuil {snap.threshold_days:g} jours, {body['duration_s']} s"
    )
    for a in snap.alerts[:10]:
        print(
            f"  {a.level:<9} {a.article_id:>11}  {a.name[:30]:<30} stock {a.stock_estimated:>4}  "
            f"prévu/jour {a.forecast_daily:>6}  couverture {a.coverage_days:>5} j"
        )
    return 0


if __name__ == "__main__":  # pragma: no cover
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=True)
    except ImportError:
        pass
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--threshold", type=float, default=None, help="seuil de couverture en jours")
    sys.exit(asyncio.run(main(parser.parse_args())))
