"""Route GET /api/v1/catalog (écran Data Explorer) : tables, colonnes et règles métier du schéma."""

from __future__ import annotations

import httpx

from app import main
from app.routers.catalog import build_catalog
from app.services.schema_catalog import TABLES


def test_build_catalog_lists_every_table_and_rule() -> None:
    data = build_catalog()
    assert data["schema"] == "retail"
    assert [t["name"] for t in data["tables"]] == list(TABLES)
    sales = next(t for t in data["tables"] if t["name"] == "fact_sales")
    price = next(c for c in sales["columns"] if c["name"] == "price")
    assert price["type"] == "numeric"
    assert "indice" in price["description"]
    assert any("SYNTHÉTIQUE" in r for r in data["rules"])
    assert all(not r.startswith("-") for r in data["rules"])
    assert any("max(full_date)" in r for r in data["rules"])  # règle sur deux lignes gardée entière


async def test_catalog_route() -> None:
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/catalog")
    assert response.status_code == 200
    assert len(response.json()["tables"]) == len(TABLES)
