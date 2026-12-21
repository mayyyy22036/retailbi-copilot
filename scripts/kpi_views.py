"""Vue matérialisée des KPI (US-19) : création, rafraîchissement, vérification.

    python scripts/kpi_views.py --create     crée retail.mv_kpi (sql/03_kpi_views.sql) + droit de lecture
    python scripts/kpi_views.py --refresh    recalcule la vue (après load_star.py ou generate_stock.py)
    python scripts/kpi_views.py --check      compare la vue à des requêtes de référence sur fact_sales

Rôle administrateur (POSTGRES_USER / POSTGRES_PASSWORD du .env), jamais exposé par l'API.
Après --create ou --refresh, le cache sémantique est invalidé (les réponses chiffrées peuvent avoir changé).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SQL_FILE = ROOT / "sql" / "03_kpi_views.sql"

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=True)
except ImportError:  # pragma: no cover
    pass

# Requêtes de référence : calculées DIRECTEMENT sur fact_sales, avec les formules du glossaire
REFERENCE_SQL = """
SELECT SUM(s.price) AS ca, COUNT(*) AS volume,
       COUNT(DISTINCT (s.customer_key, s.date_key)) AS paniers,
       COUNT(DISTINCT s.customer_key) AS clients_actifs
FROM retail.fact_sales s JOIN retail.dim_date d USING (date_key)
WHERE d.full_date BETWEEN $1 AND $2 AND ($3 = 0 OR s.channel_id = $3)
"""
MV_SQL = """
SELECT ca, volume, paniers, clients_actifs FROM retail.mv_kpi
WHERE grain = $1 AND period_start = $2 AND channel_id = $3
"""


def admin_kwargs() -> dict[str, Any]:
    missing = [v for v in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB") if not os.getenv(v)]
    if missing:
        raise SystemExit(f"Variables absentes du .env : {', '.join(missing)}")
    return {
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ["POSTGRES_PASSWORD"],
        "database": os.environ["POSTGRES_DB"],
        "host": os.getenv("POSTGRES_HOST", "127.0.0.1"),
        "port": int(os.getenv("POSTGRES_PORT", "5433")),
    }


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


async def create(conn: Any) -> None:
    t0 = time.perf_counter()
    await conn.execute(SQL_FILE.read_text(encoding="utf-8"))
    reader = os.getenv("POSTGRES_READONLY_USER", "retailbi_reader")
    exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", reader)
    if exists:
        await conn.execute(f"GRANT SELECT ON retail.mv_kpi TO {quote_ident(reader)}")
        print(f"[OK] droit de lecture donné à {reader}")
    else:
        print(f"[ATTENTION] rôle {reader} introuvable : l'API ne pourra pas lire la vue")
    n = await conn.fetchval("SELECT count(*) FROM retail.mv_kpi")
    print(f"[OK] retail.mv_kpi créée : {n} lignes en {time.perf_counter() - t0:.1f} s")


async def refresh(conn: Any) -> None:
    t0 = time.perf_counter()
    await conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY retail.mv_kpi")
    n = await conn.fetchval("SELECT count(*) FROM retail.mv_kpi")
    print(f"[OK] retail.mv_kpi rafraîchie : {n} lignes en {time.perf_counter() - t0:.1f} s")


def close_enough(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is b
    return abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(b)))


async def check(conn: Any) -> int:
    """Compare la vue à la requête de référence sur quelques périodes (jour, semaine, mois, année ; 3 canaux)."""
    picks = []
    for grain in ("jour", "semaine", "mois", "annee"):
        picks += await conn.fetch(
            "SELECT grain, period_start, period_end FROM retail.mv_kpi WHERE grain = $1 AND channel_id = 0 "
            "ORDER BY (days_covered = days_in_period) DESC, random() LIMIT 2",
            grain,
        )
    failures = 0
    print(f"{'grain':<8} {'début':<11} canal  {'CA':>14} {'volume':>9} {'paniers':>9} {'clients':>8}  résultat")
    for pick in picks:
        for channel in (0, 1, 2):
            ref = await conn.fetchrow(REFERENCE_SQL, pick["period_start"], pick["period_end"], channel)
            mv = await conn.fetchrow(MV_SQL, pick["grain"], pick["period_start"], channel)
            if mv is None and (ref["volume"] or 0) == 0:
                continue
            ok = mv is not None and all(
                close_enough(mv[k], ref[k]) for k in ("ca", "volume", "paniers", "clients_actifs")
            )
            failures += 0 if ok else 1
            print(
                f"{pick['grain']:<8} {pick['period_start']!s:<11} {channel:^5}  {float(ref['ca'] or 0):>14.4f} "
                f"{ref['volume']:>9} {ref['paniers']:>9} {ref['clients_actifs']:>8}  {'OK' if ok else 'ÉCART'}"
            )
    failures += await check_rotation(conn)
    print(
        "\nVérification : "
        + (
            "toutes les valeurs de la vue = requêtes de référence"
            if failures == 0
            else f"{failures} écart(s) : relancez --refresh puis --check"
        )
    )
    return 0 if failures == 0 else 1


ROTATION_REF_SQL = """
WITH jours AS (SELECT full_date, week_start_date FROM retail.dim_date WHERE full_date BETWEEN $1 AND $2),
stock AS (SELECT d.full_date AS week_start, SUM(st.stock_units) AS total
          FROM retail.fact_stock st JOIN retail.dim_date d ON d.date_key = st.date_key GROUP BY d.full_date)
SELECT (SELECT COUNT(*) FROM retail.fact_sales s JOIN retail.dim_date d USING (date_key)
         WHERE d.full_date BETWEEN $1 AND $2
           AND s.article_id IN (SELECT DISTINCT article_id FROM retail.fact_stock))::numeric
       / NULLIF((SELECT AVG(total) FROM jours j JOIN stock ON stock.week_start = j.week_start_date), 0)
"""


async def check_rotation(conn: Any) -> int:
    """Rotation (glossaire) = unités vendues sur la période / stock moyen sur la période, dernier mois complet."""
    row = await conn.fetchrow(
        "SELECT period_start, period_end, unites_articles_stockes / NULLIF(stock_moyen, 0) AS rotation "
        "FROM retail.mv_kpi WHERE grain = 'mois' AND channel_id = 0 AND days_covered = days_in_period "
        "ORDER BY period_start DESC LIMIT 1"
    )
    if row is None:
        return 0
    ref = await conn.fetchval(ROTATION_REF_SQL, row["period_start"], row["period_end"])
    ok = close_enough(row["rotation"], ref)
    print(
        f"rotation {row['period_start']!s:<11} (stock synthétique) vue {float(row['rotation'] or 0):.4f} / "
        f"référence {float(ref or 0):.4f}  {'OK' if ok else 'ÉCART'}"
    )
    return 0 if ok else 1


async def invalidate_cache() -> None:
    url = os.getenv("REDIS_URL", "redis://127.0.0.1:6380/0")
    if os.getenv("CACHE_ENABLED", "1") != "1":
        return
    try:
        import redis.asyncio as redis_asyncio

        from app.services.semantic_cache import CacheConfig

        config = CacheConfig.from_env()
        client = redis_asyncio.from_url(url, socket_connect_timeout=1)
        gen = await client.incr(f"{config.namespace}:{config.version}:generation")
        await client.aclose()
        print(f"[OK] cache sémantique invalidé (génération {gen})")
    except Exception as exc:  # noqa: BLE001
        print(f"[info] cache non invalidé ({type(exc).__name__}) : Redis arrêté ? Sans effet si le cache est vide.")


async def main(args: argparse.Namespace) -> int:
    import asyncpg

    conn = await asyncpg.connect(**admin_kwargs())
    status = 0
    try:
        if args.create:
            await create(conn)
        if args.refresh:
            await refresh(conn)
        if args.check:
            status = await check(conn)
    finally:
        await conn.close()
    if args.create or args.refresh:
        await invalidate_cache()
    return status


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--create", action="store_true", help="crée (ou recrée) la vue matérialisée")
    parser.add_argument("--refresh", action="store_true", help="recalcule la vue (sans bloquer les lectures)")
    parser.add_argument("--check", action="store_true", help="compare la vue à des requêtes de référence")
    args = parser.parse_args(argv)
    if not (args.create or args.refresh or args.check):
        parser.error("choisissez --create, --refresh ou --check")
    return args


if __name__ == "__main__":
    sys.exit(asyncio.run(main(parse_args())))
