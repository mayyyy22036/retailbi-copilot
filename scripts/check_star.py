"""Vérifie la base en étoile AVEC LE RÔLE EN LECTURE SEULE (comme le fera le Text-to-SQL).

    python scripts/check_star.py

Contrôles : nombre de lignes par table, aucune colonne personnelle, stock marqué synthétique,
requête KPI d'exemple, et écriture refusée. Code de sortie 1 si un contrôle échoue.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.database import get_reader_engine

TABLES = ["dim_date", "dim_channel", "dim_article", "dim_customer", "fact_sales", "fact_stock"]
FORBIDDEN_COLUMNS = {"customer_id", "postal_code", "age", "fn", "active"}

KPI_SQL = """
SELECT a.colour_group_name, count(*) AS units, round(sum(f.price), 2) AS revenue_index
FROM fact_sales f
JOIN dim_article a USING (article_id)
JOIN dim_date d USING (date_key)
WHERE d.full_date > (SELECT max(full_date) FROM dim_date d2
                     JOIN fact_sales f2 USING (date_key)) - 56
GROUP BY a.colour_group_name
ORDER BY units DESC
LIMIT 5
"""


async def main() -> int:
    ok = True
    engine = get_reader_engine()
    async with engine.connect() as conn:
        who = (await conn.execute(text("SELECT current_user"))).scalar_one()
        print(f"Connecté en tant que : {who}\n")

        print("Lignes par table :")
        for t in TABLES:
            n = (await conn.execute(text(f"SELECT count(*) FROM retail.{t}"))).scalar_one()
            print(f"  {t:<13} {n:>12,}")
            ok &= n > 0

        cols = (
            (
                await conn.execute(
                    text("SELECT column_name FROM information_schema.columns WHERE table_schema = 'retail'")
                )
            )
            .scalars()
            .all()
        )
        leaked = FORBIDDEN_COLUMNS & {c.lower() for c in cols}
        print(f"\nColonnes personnelles exposées : {sorted(leaked) or 'aucune'}")
        ok &= not leaked

        not_synth = (await conn.execute(text("SELECT count(*) FROM fact_stock WHERE NOT is_synthetic"))).scalar_one()
        print(f"Lignes de stock non marquées synthétiques : {not_synth}")
        ok &= not_synth == 0

        print("\nTop 5 couleurs (unités, 8 dernières semaines de l'échantillon) :")
        for row in (await conn.execute(text(KPI_SQL))).all():
            print(f"  {row.colour_group_name:<20} {row.units:>8,}  indice CA {row.revenue_index}")

    for label, sql in [
        ("INSERT", "INSERT INTO dim_channel VALUES (9, 'x', 'x', 'x')"),
        ("CREATE", "CREATE TABLE retail.pirate (id int)"),
        ("DROP", "DROP TABLE fact_sales"),
    ]:
        try:
            async with engine.begin() as conn:
                await conn.execute(text(sql))
            print(f"ÉCHEC : {label} a été accepté pour le rôle en lecture seule !")
            ok = False
        except DBAPIError as exc:
            print(f"{label} refusé comme prévu ({type(exc.orig).__name__})")

    await engine.dispose()
    print("\nRÉSULTAT :", "OK" if ok else "ÉCHEC")
    return 0 if ok else 1


if __name__ == "__main__":
    load_dotenv(ROOT / ".env", override=True)
    sys.exit(asyncio.run(main()))
