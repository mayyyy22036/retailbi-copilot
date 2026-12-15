"""Tests de la validation SQL (première barrière avant PostgreSQL). Hors ligne, sans base."""

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.schema_catalog import TABLES, schema_prompt
from app.services.sql_guard import SQLValidationError, validate_sql

VALID = {
    "couleurs_8_semaines": """
        SELECT d.week_start_date, a.colour_group_name, sum(f.quantity) AS units
        FROM fact_sales f JOIN dim_date d USING (date_key) JOIN dim_article a USING (article_id)
        WHERE d.week_start_date >= (SELECT max(week_start_date) FROM dim_date) - 7*7
        GROUP BY 1, 2 ORDER BY 1, 3 DESC""",
    "panier_moyen": """
        SELECT d.year, d.month,
               round(sum(f.price) / count(DISTINCT (f.customer_key, f.date_key)), 4) AS panier_moyen_indice
        FROM fact_sales f JOIN dim_date d USING (date_key) GROUP BY 1, 2 ORDER BY 1, 2 LIMIT 24""",
    "cte_couverture": """
        WITH last_week AS (SELECT max(date_key) AS dk FROM fact_stock)
        SELECT s.article_id, s.stock_units FROM fact_stock s JOIN last_week l ON s.date_key = l.dk
        ORDER BY s.stock_units LIMIT 10""",
    "schema_explicite": "SELECT channel_label FROM retail.dim_channel",
    "union": "SELECT age_band AS v FROM dim_customer UNION SELECT season FROM dim_date",
}

REJECTED = {
    "delete": ("DELETE FROM fact_sales", "SELECT"),
    "drop": ("DROP TABLE fact_sales", "SELECT"),
    "update": ("UPDATE dim_article SET prod_name = 'x'", "SELECT"),
    "deux_instructions": ("SELECT 1 FROM dim_date; DROP TABLE fact_sales", "Une seule"),
    "cte_delete": ("WITH x AS (DELETE FROM fact_sales RETURNING *) SELECT * FROM x", "DELETE"),
    "select_into": ("SELECT * INTO copie FROM dim_date", "INTO"),
    "for_update": ("SELECT * FROM dim_date FOR UPDATE", "LOCK"),
    "table_systeme": ("SELECT * FROM pg_user", "Table inconnue"),
    "autre_schema": ("SELECT * FROM public.chat_history", "Schéma interdit"),
    "information_schema": ("SELECT * FROM information_schema.tables", "Schéma interdit"),
    "colonne_csv": ("SELECT customer_id FROM dim_customer", "Colonne inconnue"),
    "code_postal": ("SELECT postal_code FROM dim_customer", "Colonne inconnue"),
    "pg_sleep": ("SELECT pg_sleep(30) FROM dim_date", "Fonction interdite"),
    "current_setting": ("SELECT current_setting('is_superuser') FROM dim_date", "Fonction interdite"),
    "copy": ("COPY fact_sales TO '/tmp/x.csv'", "SELECT"),
    "sans_table": ("SELECT 1", "au moins une table"),
    "limit_non_numerique": ("SELECT * FROM dim_date LIMIT ALL", "LIMIT"),
    "vide": ("   ", "vide"),
    "illisible": ("SELEC FROM WHERE", "."),
}


@pytest.mark.parametrize("name", VALID)
def test_valid_queries_pass(name):
    result = validate_sql(VALID[name])
    assert result.tables
    assert re.search(r"LIMIT \d+$", result.sql)


@pytest.mark.parametrize("name", REJECTED)
def test_dangerous_or_unknown_queries_are_rejected(name):
    sql, reason = REJECTED[name]
    with pytest.raises(SQLValidationError, match=reason):
        validate_sql(sql)


def test_limit_is_added_when_missing():
    result = validate_sql("SELECT season FROM dim_date", max_rows=50)
    assert result.limit_added and result.limit == 50
    assert result.sql.endswith("LIMIT 50")


def test_limit_is_capped():
    result = validate_sql("SELECT season FROM dim_date LIMIT 100000", max_rows=200)
    assert result.limit == 200 and result.sql.endswith("LIMIT 200")


def test_small_limit_is_kept():
    result = validate_sql("SELECT season FROM dim_date LIMIT 5")
    assert result.limit == 5 and not result.limit_added


def test_trailing_semicolon_is_accepted():
    assert validate_sql("SELECT season FROM dim_date;").tables == ["dim_date"]


def test_tables_are_reported_for_the_source_drawer():
    result = validate_sql(VALID["couleurs_8_semaines"])
    assert result.tables == ["fact_sales", "dim_date", "dim_article"]


def test_catalog_matches_sql_schema():
    """Le catalogue (prompt + liste blanche) doit refléter exactement sql/01_schema.sql."""
    schema_file = ROOT / "sql" / "01_schema.sql"
    if not schema_file.exists():
        pytest.skip("sql/01_schema.sql absent (branche feat/s4-sql-etoile non fusionnée)")
    sql = schema_file.read_text(encoding="utf-8").lower()
    for table, cols in TABLES.items():
        block = re.search(rf"create table retail\.{table} \((.*?)\n\);", sql, re.DOTALL)
        assert block, table
        declared = re.findall(r"^\s+([a-z_]+)\s+(?:integer|bigint|smallint|text|date|boolean|numeric)",
                              block.group(1), re.MULTILINE)
        assert declared == [c for c, _, _ in cols], table


def test_schema_prompt_mentions_every_table_and_key_rules():
    prompt = schema_prompt()
    for table in TABLES:
        assert f"Table {table}" in prompt
    assert "SYNTHÉTIQUE" in prompt and "PAS des euros" in prompt
