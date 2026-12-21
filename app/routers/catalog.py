"""Catalogue des données pour l'écran Data Explorer : tables, colonnes (type + description) et règles métier.

GET /api/v1/catalog   lu dans schema_catalog (source unique de la liste blanche SQL) : aucune requête en base.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.services.schema_catalog import BUSINESS_RULES, SCHEMA, TABLES

router = APIRouter(prefix="/api/v1", tags=["données"])


def build_catalog() -> dict[str, Any]:
    rules: list[str] = []
    for line in BUSINESS_RULES.splitlines():
        if line.startswith("- "):
            rules.append(line[2:].strip())
        elif rules and line.strip():  # suite d'une règle sur plusieurs lignes
            rules[-1] += " " + line.strip()
    return {
        "schema": SCHEMA,
        "tables": [
            {
                "name": table,
                "columns": [{"name": col, "type": typ, "description": desc} for col, typ, desc in cols],
            }
            for table, cols in TABLES.items()
        ],
        "rules": rules,
    }


@router.get("/catalog")
async def catalog() -> dict[str, Any]:
    return build_catalog()
