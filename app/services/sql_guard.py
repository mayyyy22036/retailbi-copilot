"""Validation du SQL généré par le LLM, AVANT toute exécution (première barrière).

La deuxième barrière est le rôle PostgreSQL « retailbi_reader » (lecture seule, schéma retail seulement).

Règles :
  1. une seule instruction ;
  2. lecture seulement : SELECT (avec WITH / UNION possibles), pas de SELECT INTO ni FOR UPDATE ;
  3. tables de la liste blanche uniquement (schéma « retail ») ;
  4. colonnes de la liste blanche, ou alias définis dans la requête ;
  5. fonctions système interdites (pg_*, dblink, lo_*, set_config...) ;
  6. LIMIT obligatoire : ajouté s'il manque, ramené au maximum s'il est trop grand ;
  7. CURRENT_DATE / now() interdits (les données H&M s'arrêtent en 2020).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.services.schema_catalog import COLUMN_NAMES, SCHEMA, TABLE_NAMES

DEFAULT_MAX_ROWS = 200

FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Copy,
    exp.Into,
    exp.Lock,
    exp.Grant,
    exp.Set,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Use,
    exp.TruncateTable,
)
FORBIDDEN_FUNCTION_PREFIXES = (
    "pg_",
    "lo_",
    "dblink",
    "set_config",
    "current_setting",
    "query_to_xml",
    "txid_",
    "inet_server",
    "version",
)


class SQLValidationError(ValueError):
    """Le SQL ne respecte pas les règles : il ne sera jamais exécuté."""


@dataclass(frozen=True)
class ValidatedSQL:
    sql: str  # requête normalisée, LIMIT compris
    tables: list[str]  # tables utilisées (pour le Source Drawer)
    limit: int
    limit_added: bool


def _function_name(func: exp.Func) -> str:
    if isinstance(func, exp.Anonymous):
        return str(func.name).lower()
    return func.sql_name().lower()


def _defined_aliases(tree: Any) -> set[str]:
    """Alias de colonnes, de tables et de CTE définis dans la requête (le LLM a le droit de les réutiliser)."""
    names: set[str] = set()
    for node in tree.find_all(exp.Alias, exp.TableAlias, exp.CTE):
        if node.alias:
            names.add(node.alias.lower())
        if isinstance(node, exp.TableAlias):
            names.update(c.name.lower() for c in node.columns)
    return names


def validate_sql(sql: str, max_rows: int = DEFAULT_MAX_ROWS) -> ValidatedSQL:
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        raise SQLValidationError("Requête vide.")
    try:
        statements = [s for s in sqlglot.parse(text, read="postgres") if s is not None]
    except ParseError as exc:
        raise SQLValidationError(f"SQL illisible : {str(exc).splitlines()[0]}") from exc
    if len(statements) != 1:
        raise SQLValidationError("Une seule instruction SQL est autorisée.")
    tree = statements[0]

    if not isinstance(tree, exp.Query):
        raise SQLValidationError(f"Seules les requêtes SELECT sont autorisées (reçu : {tree.key.upper()}).")
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise SQLValidationError(f"Instruction interdite : {node.key.upper()}.")

    cte_names = {cte.alias.lower() for cte in tree.find_all(exp.CTE)}
    tables: list[str] = []
    for table in tree.find_all(exp.Table):
        name = table.name.lower()
        db = (table.db or "").lower()
        if name in cte_names and not db:
            continue
        if db and db != SCHEMA:
            raise SQLValidationError(f"Schéma interdit : {db}. Seul « {SCHEMA} » est accessible.")
        if name not in TABLE_NAMES:
            raise SQLValidationError(f"Table inconnue ou interdite : {name}.")
        if name not in tables:
            tables.append(name)
    if not tables:
        raise SQLValidationError("La requête doit lire au moins une table du schéma retail.")

    allowed_columns = COLUMN_NAMES | _defined_aliases(tree)
    for column in tree.find_all(exp.Column):
        name = column.name.lower()
        if name and name not in allowed_columns:
            raise SQLValidationError(f"Colonne inconnue : {name}.")

    for node in tree.find_all(exp.CurrentDate, exp.CurrentTimestamp, exp.CurrentTime, exp.Anonymous):
        if isinstance(node, exp.Anonymous) and str(node.name).lower() not in ("now", "localtimestamp"):
            continue
        raise SQLValidationError(
            "CURRENT_DATE / now() interdits : les données s'arrêtent avant aujourd'hui, "
            "utiliser la dernière date de vente (filtre date_key)."
        )

    for func in tree.find_all(exp.Func):
        name = _function_name(func)
        if name.startswith(FORBIDDEN_FUNCTION_PREFIXES):
            raise SQLValidationError(f"Fonction interdite : {name}.")

    limit_node = tree.args.get("limit")
    limit_added = False
    limit = max_rows
    if limit_node is None:
        tree = tree.limit(max_rows)
        limit_added = True
    else:
        value = limit_node.expression
        if not isinstance(value, exp.Literal) or value.is_string:
            raise SQLValidationError("LIMIT doit être un nombre entier.")
        limit = int(value.this)
        if limit > max_rows:
            tree = tree.limit(max_rows)
            limit = max_rows

    return ValidatedSQL(sql=tree.sql(dialect="postgres"), tables=tables, limit=limit, limit_added=limit_added)
