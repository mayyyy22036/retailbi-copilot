"""Génère la table retail.fact_stock (stock SYNTHÉTIQUE, US-16) de façon reproductible.

H&M ne publie pas de stock : on en fabrique un, de façon transparente et rejouable.
    python scripts/generate_stock.py                  # graine 42, 500 articles les plus vendus
    python scripts/generate_stock.py --seed 7 --top-n 300 --shortage-rate 0.08
    python scripts/generate_stock.py --dry-run        # calcule et affiche l'empreinte, sans écrire

Modèle (simple et annoncé comme tel) :
    relevé chaque lundi, pour les N articles les plus vendus ;
    stock = ventes moyennes des 4 semaines précédentes x couverture cible de l'article (1,5 à 4 semaines)
            x bruit log-normal ;
    une part des semaines (5 % par défaut) est en quasi-rupture (0 à 50 % d'une semaine de ventes),
    pour que les alertes aient quelque chose à montrer.
Reproductible : un générateur aléatoire PAR ARTICLE, initialisé par (graine, article_id). La même graine donne
exactement les mêmes lignes, et ajouter des articles ne change pas le stock des autres. L'empreinte SHA-256
affichée à la fin permet de le prouver (deux exécutions = même empreinte).
Chaque ligne porte is_synthetic = TRUE, generator_version et seed.

Écrit avec le compte administrateur (POSTGRES_USER), jamais avec le rôle en lecture seule.
Remplace le contenu de fact_stock dans UNE transaction (DELETE puis COPY) : les droits du rôle lecteur
et la vue matérialisée des KPI restent en place (lancer ensuite scripts/refresh_kpi.py si elle existe).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
GENERATOR_VERSION = "stock-v2"

WEEKLY_SALES_SQL = """
WITH top_articles AS (
    SELECT article_id FROM retail.fact_sales
    GROUP BY article_id ORDER BY sum(quantity) DESC, article_id LIMIT $1
), weeks AS (
    SELECT DISTINCT to_char(week_start_date, 'YYYYMMDD')::int AS week_key, week_start_date
    FROM retail.dim_date
), sales AS (
    SELECT d.week_start_date, f.article_id, sum(f.quantity)::int AS units
    FROM retail.fact_sales f JOIN retail.dim_date d USING (date_key)
    WHERE f.article_id IN (SELECT article_id FROM top_articles)
    GROUP BY 1, 2
)
SELECT w.week_key, a.article_id, coalesce(s.units, 0) AS units
FROM weeks w CROSS JOIN top_articles a
LEFT JOIN sales s ON s.week_start_date = w.week_start_date AND s.article_id = a.article_id
ORDER BY a.article_id, w.week_key
"""


def generate_stock(weekly: pd.DataFrame, seed: int, shortage_rate: float = 0.05) -> pd.DataFrame:
    """weekly : colonnes week_key (lundi AAAAMMJJ), article_id, units. Fonction pure, testée hors ligne."""
    out = []
    for article_id, grp in weekly.sort_values(["article_id", "week_key"]).groupby("article_id", sort=True):
        rng = np.random.default_rng([int(seed), int(article_id)])
        units = grp["units"].to_numpy(dtype=float)
        forecast = pd.Series(units).shift(1).rolling(4, min_periods=1).mean().to_numpy()
        forecast = np.where(np.isnan(forecast), units.mean(), forecast)
        forecast = np.maximum(forecast, 1.0)
        cover = rng.uniform(1.5, 4.0)
        noise = rng.lognormal(mean=0.0, sigma=0.35, size=len(units))
        stock = np.rint(forecast * cover * noise)
        shortage = rng.random(len(units)) < shortage_rate
        stock[shortage] = np.floor(rng.uniform(0.0, 0.5, int(shortage.sum())) * forecast[shortage])
        out.append(
            pd.DataFrame(
                {
                    "date_key": grp["week_key"].to_numpy(dtype="int32"),
                    "article_id": int(article_id),
                    "stock_units": np.maximum(stock, 0).astype("int32"),
                }
            )
        )
    stock_df = (
        pd.concat(out, ignore_index=True)
        if out
        else pd.DataFrame({"date_key": [], "article_id": [], "stock_units": []}, dtype="int64")
    )
    stock_df["is_synthetic"] = True
    stock_df["generator_version"] = GENERATOR_VERSION
    stock_df["seed"] = int(seed)
    return stock_df


def fingerprint(stock: pd.DataFrame) -> str:
    """Empreinte du contenu (indépendante de l'ordre des lignes) : prouve la reproductibilité."""
    cols = ["date_key", "article_id", "stock_units"]
    canon = stock[cols].astype("int64").sort_values(cols[:2]).to_csv(index=False, header=False)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def stock_summary(stock: pd.DataFrame) -> dict[str, float | int]:
    return {
        "lignes": len(stock),
        "articles": int(stock["article_id"].nunique()) if len(stock) else 0,
        "semaines": int(stock["date_key"].nunique()) if len(stock) else 0,
        "stock_median": float(stock["stock_units"].median()) if len(stock) else 0.0,
        "lignes_a_zero": int((stock["stock_units"] == 0).sum()),
    }


def admin_connect_kwargs() -> dict[str, object]:
    missing = [v for v in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB") if not os.getenv(v)]
    if missing:
        sys.exit(f"Variables absentes du .env : {', '.join(missing)}")
    return {
        "host": os.getenv("POSTGRES_HOST", "127.0.0.1"),
        "port": int(os.getenv("POSTGRES_PORT", "5433")),
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ["POSTGRES_PASSWORD"],
        "database": os.environ["POSTGRES_DB"],
    }


async def main(args: argparse.Namespace) -> None:  # pragma: no cover - nécessite PostgreSQL
    import asyncpg

    t0 = time.perf_counter()
    conn = await asyncpg.connect(**admin_connect_kwargs())
    try:
        rows = await conn.fetch(WEEKLY_SALES_SQL, args.top_n)
        weekly = pd.DataFrame([dict(r) for r in rows], columns=["week_key", "article_id", "units"])
        stock = generate_stock(weekly, args.seed, args.shortage_rate)
        summary = stock_summary(stock)
        print(f"Stock synthétique {GENERATOR_VERSION}, graine {args.seed} : {summary}")
        print(f"Empreinte SHA-256 : {fingerprint(stock)}")
        if args.dry_run:
            print("--dry-run : rien n'est écrit.")
            return
        buf = io.BytesIO(stock.to_csv(index=False, header=False).encode("utf-8"))
        async with conn.transaction():
            await conn.execute("DELETE FROM retail.fact_stock")
            await conn.copy_to_table(
                "fact_stock", source=buf, columns=list(stock.columns), schema_name="retail", format="csv"
            )
        await conn.execute("ANALYZE retail.fact_stock")
        n = await conn.fetchval("SELECT count(*) FROM retail.fact_stock WHERE is_synthetic")
        print(f"fact_stock remplacée : {n:,} lignes synthétiques en {time.perf_counter() - t0:.1f} s")
    finally:
        await conn.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--top-n", type=int, default=500, help="nombre d'articles suivis en stock")
    p.add_argument("--shortage-rate", type=float, default=0.05, help="part des semaines en quasi-rupture")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args(argv)


if __name__ == "__main__":  # pragma: no cover
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=True)
    except ImportError:
        pass
    asyncio.run(main(parse_args()))
