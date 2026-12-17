"""Charge les CSV H&M dans PostgreSQL sous forme de modèle en étoile (schéma « retail »).

Une seule commande refait toute la base, à l'identique :
    python scripts/load_star.py --sample-pct 5

Étapes :
  1. crée le schéma (sql/01_schema.sql ; l'ancien schéma « retail » est supprimé) ;
  2. dim_channel, dim_article (tous les articles) ;
  3. échantillon de clients (graine fixe) -> dim_customer pseudonymisée ;
  4. fact_sales : transactions de ces clients seulement, lues par blocs ;
  5. dim_date (du lundi de la 1re vente au dimanche de la dernière) ;
  6. fact_stock SYNTHÉTIQUE pour les articles les plus vendus (graine fixe) ;
  7. clés, index, statistiques (sql/02_constraints.sql) ;
  8. rôle PostgreSQL en lecture seule sur le schéma « retail ».

Connexion : variables du fichier .env (jamais dans Git)
  POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_DB, POSTGRES_HOST (127.0.0.1), POSTGRES_PORT (5433)
  POSTGRES_READONLY_USER (retailbi_reader), POSTGRES_READONLY_PASSWORD
"""

from __future__ import annotations

import argparse
import asyncio
import io
import math
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv absent : on lit seulement l'environnement

    def load_dotenv(*_args, **_kwargs):  # type: ignore[no-redef]
        return False


ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "sql"
SCHEMA = "retail"
STOCK_GENERATOR_VERSION = "stock-v1"

ARTICLE_COLUMNS = [
    "article_id",
    "product_code",
    "prod_name",
    "product_type_name",
    "product_group_name",
    "graphical_appearance_name",
    "colour_group_name",
    "perceived_colour_value_name",
    "perceived_colour_master_name",
    "department_name",
    "index_name",
    "index_group_name",
    "section_name",
    "garment_group_name",
    "detail_desc",
]
CHANNELS = [
    (1, "canal_1", "Canal 1", "Valeur sales_channel_id = 1 du jeu H&M ; signification non documentée par H&M."),
    (2, "canal_2", "Canal 2", "Valeur sales_channel_id = 2 du jeu H&M ; signification non documentée par H&M."),
]


# ---------------------------------------------------------------------------
# Transformations pures (testées hors ligne dans tests/test_load_star.py)
# ---------------------------------------------------------------------------


def age_band(age: float | None) -> str:
    """Âge exact -> tranche. L'âge exact n'est jamais stocké."""
    if age is None or (isinstance(age, float) and math.isnan(age)):
        return "inconnu"
    age = int(age)
    if age < 20:
        return "<20"
    if age >= 60:
        return "60+"
    low = (age // 10) * 10
    return f"{low}-{low + 9}"


def date_keys(dates: pd.Series) -> pd.Series:
    """'2020-09-22' -> 20200922 (entier)."""
    return dates.str.replace("-", "", regex=False).astype("int32")


def sample_customers(customers: pd.DataFrame, pct: float, seed: int) -> pd.DataFrame:
    """Tire pct % des clients et leur donne une clé entière sans lien avec l'identifiant H&M.

    Retourne customer_id (gardé en mémoire seulement, jamais écrit en base) + customer_key.
    """
    if not 0 < pct <= 100:
        raise ValueError("--sample-pct doit être entre 0 (exclu) et 100")
    sampled = customers.sample(frac=pct / 100.0, random_state=seed) if pct < 100 else customers.copy()
    # ordre mélangé : la clé ne révèle ni l'ordre du fichier ni l'identifiant
    sampled = sampled.sample(frac=1.0, random_state=seed + 1).reset_index(drop=True)
    sampled["customer_key"] = np.arange(1, len(sampled) + 1, dtype="int32")
    return sampled


def transform_customers(sampled: pd.DataFrame) -> pd.DataFrame:
    """Ne garde que des attributs non identifiants (pas de code postal, pas d'âge exact)."""
    news = sampled["fashion_news_frequency"].fillna("inconnu").astype(str).str.upper()
    news = news.replace({"INCONNU": "inconnu"})
    return pd.DataFrame(
        {
            "customer_key": sampled["customer_key"],
            "age_band": sampled["age"].map(age_band),
            "club_member_status": sampled["club_member_status"].fillna("inconnu").astype(str),
            "fashion_news_frequency": news,
        }
    )


def transform_transactions(chunk: pd.DataFrame, key_by_customer: dict[str, int]) -> pd.DataFrame:
    """Filtre les clients échantillonnés et remplace l'identifiant H&M par la clé pseudonyme."""
    keys = chunk["customer_id"].map(key_by_customer)
    kept = chunk[keys.notna()]
    return pd.DataFrame(
        {
            "date_key": date_keys(kept["t_dat"]),
            "article_id": kept["article_id"].astype("int64"),
            "customer_key": keys[keys.notna()].astype("int32"),
            "channel_id": kept["sales_channel_id"].astype("int16"),
            "price": kept["price"].round(6),
        }
    )


def generate_stock(weekly: pd.DataFrame, seed: int) -> pd.DataFrame:
    """Stock SYNTHÉTIQUE hebdomadaire à partir des ventes hebdomadaires.

    weekly : colonnes week_key (lundi AAAAMMJJ), article_id, units (0 si aucune vente).
    Modèle (simple et annoncé comme tel) :
      prévision = moyenne des ventes des 4 semaines précédentes (moyenne de l'article au début) ;
      stock = prévision x couverture cible de l'article (1,5 à 4 semaines) x bruit log-normal ;
      5 % des semaines : quasi-rupture (0 à 50 % de la prévision) pour tester les alertes.
    """
    rng = np.random.default_rng(seed)
    out = []
    for article_id, grp in weekly.sort_values(["article_id", "week_key"]).groupby("article_id", sort=True):
        units = grp["units"].to_numpy(dtype=float)
        forecast = pd.Series(units).shift(1).rolling(4, min_periods=1).mean().to_numpy()
        forecast = np.where(np.isnan(forecast), units.mean(), forecast)
        forecast = np.maximum(forecast, 1.0)
        cover = rng.uniform(1.5, 4.0)
        noise = rng.lognormal(mean=0.0, sigma=0.35, size=len(units))
        stock = np.rint(forecast * cover * noise)
        shortage = rng.random(len(units)) < 0.05
        stock[shortage] = np.floor(rng.uniform(0.0, 0.5, shortage.sum()) * forecast[shortage])
        out.append(
            pd.DataFrame(
                {
                    "date_key": grp["week_key"].to_numpy(dtype="int32"),
                    "article_id": article_id,
                    "stock_units": np.maximum(stock, 0).astype("int32"),
                }
            )
        )
    stock_df = (
        pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["date_key", "article_id", "stock_units"])
    )
    stock_df["is_synthetic"] = True
    stock_df["generator_version"] = STOCK_GENERATOR_VERSION
    stock_df["seed"] = seed
    return stock_df


# ---------------------------------------------------------------------------
# Accès PostgreSQL (asyncpg)
# ---------------------------------------------------------------------------


def admin_connect_kwargs() -> dict:
    missing = [v for v in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB") if not os.getenv(v)]
    if missing:
        sys.exit(f"Variables absentes du .env : {', '.join(missing)}")
    return {
        "host": os.getenv("POSTGRES_HOST", "127.0.0.1"),  # pas « localhost » : IPv6 lent sous Windows
        "port": int(os.getenv("POSTGRES_PORT", "5433")),
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ["POSTGRES_PASSWORD"],
        "database": os.environ["POSTGRES_DB"],
    }


async def copy_df(conn, table: str, df: pd.DataFrame) -> int:
    """Insère un DataFrame avec COPY (des dizaines de fois plus rapide que des INSERT)."""
    if df.empty:
        return 0
    buf = io.BytesIO(df.to_csv(index=False, header=False).encode("utf-8"))
    await conn.copy_to_table(table, source=buf, columns=list(df.columns), schema_name=SCHEMA, format="csv")
    return len(df)


DIM_DATE_SQL = """
INSERT INTO retail.dim_date
SELECT to_char(d, 'YYYYMMDD')::int,
       d::date,
       extract(year FROM d)::smallint,
       extract(quarter FROM d)::smallint,
       extract(month FROM d)::smallint,
       (ARRAY['janvier','février','mars','avril','mai','juin','juillet','août',
              'septembre','octobre','novembre','décembre'])[extract(month FROM d)::int],
       extract(isoyear FROM d)::smallint,
       extract(week FROM d)::smallint,
       date_trunc('week', d)::date,
       extract(isodow FROM d)::smallint,
       (ARRAY['lundi','mardi','mercredi','jeudi','vendredi','samedi','dimanche'])[extract(isodow FROM d)::int],
       extract(isodow FROM d) >= 6,
       CASE WHEN extract(month FROM d) IN (12, 1, 2) THEN 'hiver'
            WHEN extract(month FROM d) IN (3, 4, 5) THEN 'printemps'
            WHEN extract(month FROM d) IN (6, 7, 8) THEN 'été'
            ELSE 'automne' END
FROM generate_series(
        date_trunc('week', (SELECT to_date(min(date_key)::text, 'YYYYMMDD') FROM retail.fact_sales)),
        date_trunc('week', (SELECT to_date(max(date_key)::text, 'YYYYMMDD') FROM retail.fact_sales))
            + interval '6 days',
        interval '1 day') AS d
"""

WEEKLY_SALES_SQL = """
WITH top_articles AS (
    SELECT article_id FROM retail.fact_sales
    GROUP BY article_id ORDER BY count(*) DESC, article_id LIMIT $1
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
"""


async def create_readonly_role(conn, user: str, password: str, database: str) -> None:
    """Rôle de connexion qui ne peut que lire le schéma retail (utilisé par le Text-to-SQL)."""
    exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", user)
    verb = "ALTER" if exists else "CREATE"
    stmt = await conn.fetchval(
        f"SELECT format('{verb} ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
        "NOINHERIT PASSWORD %L', $1::text, $2::text)",
        user,
        password,
    )
    await conn.execute(stmt)
    ident = await conn.fetchval("SELECT quote_ident($1)", user)
    db = await conn.fetchval("SELECT quote_ident($1)", database)
    for sql in (
        f"GRANT CONNECT ON DATABASE {db} TO {ident}",
        f"REVOKE CREATE ON SCHEMA public FROM {ident}",
        f"GRANT USAGE ON SCHEMA {SCHEMA} TO {ident}",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA {SCHEMA} TO {ident}",
        f"ALTER ROLE {ident} SET default_transaction_read_only = on",
        f"ALTER ROLE {ident} SET statement_timeout = '10s'",
        f"ALTER ROLE {ident} SET search_path = {SCHEMA}",
    ):
        await conn.execute(sql)


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------


def log(msg: str, t0: float) -> None:
    print(f"[{time.perf_counter() - t0:7.1f} s] {msg}", flush=True)


async def main(args: argparse.Namespace) -> None:
    t0 = time.perf_counter()
    raw = Path(args.raw_dir)
    files = {n: raw / f"{n}.csv" for n in ("articles", "customers", "transactions_train")}
    for f in files.values():
        if not f.exists():
            sys.exit(f"Fichier introuvable : {f}")

    import asyncpg  # import ici pour que les tests hors ligne n'en dépendent pas

    kw = admin_connect_kwargs()
    ro_user = os.getenv("POSTGRES_READONLY_USER", "retailbi_reader")
    ro_password = os.getenv("POSTGRES_READONLY_PASSWORD")
    if not args.skip_role and not ro_password:
        sys.exit("Ajoutez POSTGRES_READONLY_PASSWORD dans le .env (ou lancez avec --skip-role).")

    conn = await asyncpg.connect(**kw)
    log(f"Connecté à {kw['host']}:{kw['port']}/{kw['database']} en tant que {kw['user']}", t0)
    try:
        await conn.execute((SQL_DIR / "01_schema.sql").read_text(encoding="utf-8"))
        log("Schéma « retail » recréé", t0)

        await conn.copy_records_to_table("dim_channel", records=CHANNELS, schema_name=SCHEMA)

        articles = pd.read_csv(
            files["articles"], usecols=ARTICLE_COLUMNS, dtype={"article_id": "int64", "product_code": "int64"}
        )
        n = await copy_df(conn, "dim_article", articles[ARTICLE_COLUMNS])
        log(f"dim_article : {n:,} articles", t0)

        customers = pd.read_csv(files["customers"], dtype={"customer_id": str})
        sampled = sample_customers(customers, args.sample_pct, args.seed)
        n = await copy_df(conn, "dim_customer", transform_customers(sampled))
        key_by_customer = dict(zip(sampled["customer_id"], sampled["customer_key"].astype(int)))
        del customers, sampled
        log(f"dim_customer : {n:,} clients ({args.sample_pct} % de l'échantillon, graine {args.seed})", t0)

        total_read = total_kept = 0
        reader = pd.read_csv(
            files["transactions_train"],
            chunksize=args.chunksize,
            usecols=["t_dat", "customer_id", "article_id", "price", "sales_channel_id"],
            dtype={
                "t_dat": str,
                "customer_id": str,
                "article_id": "int64",
                "price": "float64",
                "sales_channel_id": "int16",
            },
        )
        for chunk in reader:
            if args.since:
                chunk = chunk[chunk["t_dat"] >= args.since]
            total_read += len(chunk)
            total_kept += await copy_df(conn, "fact_sales", transform_transactions(chunk, key_by_customer))
            log(f"fact_sales : {total_kept:,} lignes gardées sur {total_read:,} lues", t0)
            if args.max_rows and total_read >= args.max_rows:
                log(f"Arrêt à --max-rows {args.max_rows:,}", t0)
                break
        if total_kept == 0:
            sys.exit("Aucune vente chargée : vérifiez --since et --sample-pct.")

        await conn.execute(DIM_DATE_SQL)
        n = await conn.fetchval("SELECT count(*) FROM retail.dim_date")
        log(f"dim_date : {n:,} jours", t0)

        weekly = pd.DataFrame(
            [dict(r) for r in await conn.fetch(WEEKLY_SALES_SQL, args.stock_top_n)],
            columns=["week_key", "article_id", "units"],
        )
        n = await copy_df(conn, "fact_stock", generate_stock(weekly, args.seed))
        log(f"fact_stock (SYNTHÉTIQUE) : {n:,} lignes pour {args.stock_top_n} articles", t0)

        await conn.execute((SQL_DIR / "02_constraints.sql").read_text(encoding="utf-8"))
        log("Clés, index et statistiques posés", t0)

        if not args.skip_role:
            await create_readonly_role(conn, ro_user, ro_password, kw["database"])
            log(f"Rôle en lecture seule « {ro_user} » prêt", t0)
    finally:
        await conn.close()
    log("Terminé. Vérifiez avec : python scripts/check_star.py", t0)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raw-dir", default=str(ROOT / "data" / "raw"), help="dossier des 3 CSV H&M")
    p.add_argument(
        "--sample-pct", type=float, default=5.0, help="pourcentage de clients gardés (5 = environ 1,6 M de ventes)"
    )
    p.add_argument("--since", help="ne garder que les ventes depuis cette date (AAAA-MM-JJ)")
    p.add_argument("--seed", type=int, default=42, help="graine (échantillon et stock synthétique)")
    p.add_argument("--stock-top-n", type=int, default=500, help="nombre d'articles avec un stock synthétique")
    p.add_argument("--chunksize", type=int, default=2_000_000, help="lignes lues par bloc")
    p.add_argument("--max-rows", type=int, default=0, help="arrêter après N lignes lues (essai rapide)")
    p.add_argument("--skip-role", action="store_true", help="ne pas créer le rôle en lecture seule")
    return p.parse_args(argv)


if __name__ == "__main__":
    load_dotenv(ROOT / ".env")
    asyncio.run(main(parse_args()))
