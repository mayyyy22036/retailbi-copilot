"""Routes « pilotage » : KPI (US-19), métriques de tracing (US-09) et cache sémantique (US-10).

GET  /api/v1/kpi/definitions     définitions et formules, lues dans le glossaire
GET  /api/v1/kpi                 série d'une plage (grain jour | semaine | mois | annee, canal 0 | 1 | 2)
GET  /api/v1/kpi/summary         dernière période complète vs précédente (croissance)
GET  /api/v1/metrics             p50 / p95 TTFT, durée totale, latence par étape, cache, jetons, coût
GET  /api/v1/metrics/traces      dernières traces (une par question)
GET  /api/v1/cache/stats         état du cache sémantique
POST /api/v1/cache/invalidate    vide le cache (nouvelle génération) ; jeton CACHE_ADMIN_TOKEN si défini
"""

from __future__ import annotations

import logging
import os
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from app.services import kpi as kpi_service
from app.services.pipeline import get_observability

router = APIRouter(prefix="/api/v1", tags=["pilotage"])
logger = logging.getLogger("retailbi.api.insights")

_DEFINITIONS: dict[str, list[dict[str, Any]]] = {}


def get_repository() -> kpi_service.KpiRepository:
    return kpi_service.PgKpiRepository()


def definitions() -> list[dict[str, Any]]:
    if "all" not in _DEFINITIONS:
        _DEFINITIONS["all"] = kpi_service.load_definitions()
    return _DEFINITIONS["all"]


def _grain(value: str) -> str:
    try:
        return kpi_service.normalize_grain(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _db_error(exc: Exception) -> HTTPException:
    message = str(getattr(exc, "orig", exc)).splitlines()[0][:200] if str(exc) else type(exc).__name__
    if "mv_kpi" in message and ("does not exist" in message or "n'existe pas" in message):
        message = "vue retail.mv_kpi absente : lancez « python scripts/kpi_views.py --create »"
    return HTTPException(status_code=503, detail=f"KPI indisponibles : {message}")


Repo = Annotated[kpi_service.KpiRepository, Depends(get_repository)]


@router.get("/kpi/definitions")
async def kpi_definitions() -> dict[str, Any]:
    return {"source": str(kpi_service.glossary_path().name), "kpis": definitions()}


@router.get("/kpi")
async def kpi_series(
    repo: Repo,
    grain: str = "mois",
    start: date | None = None,
    end: date | None = None,
    channel: Annotated[int, Query(ge=0, le=2)] = 0,
) -> dict[str, Any]:
    g = _grain(grain)
    if start and end and start > end:
        raise HTTPException(status_code=422, detail="start doit précéder end")
    try:
        rows = await repo.fetch(g, start, end, channel)
        data_range = await repo.data_range()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _db_error(exc) from exc
    if g == "jour" and len(rows) > 800:
        rows = rows[-800:]
    return {
        "grain": g,
        "channel": channel,
        "channel_label": kpi_service.CHANNELS.get(channel),
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
        "series": [kpi_service.derive(r, channel) for r in rows],
        "totals": kpi_service.totals(rows, channel),
        "data_range": data_range,
        "notes": [
            "Prix normalisés par H&M : CA et prix sont des indices relatifs, pas des euros.",
            "Échantillon de 5 % des clients (toute la période).",
            "Rotation du stock calculée sur un stock SYNTHÉTIQUE (démonstration), tous canaux seulement.",
        ],
    }


@router.get("/kpi/summary")
async def kpi_summary(
    repo: Repo,
    grain: str = "mois",
    channel: Annotated[int, Query(ge=0, le=2)] = 0,
) -> dict[str, Any]:
    g = _grain(grain)
    try:
        rows = await repo.fetch(g, None, None, channel)
    except Exception as exc:  # noqa: BLE001
        raise _db_error(exc) from exc
    return {"grain": g, "channel": channel, **kpi_service.summary(rows, channel, definitions())}


@router.get("/metrics")
async def metrics(last: Annotated[int, Query(ge=1, le=500)] = 200) -> dict[str, Any]:
    obs = await get_observability()
    data = obs.recorder.metrics(last)
    data["cache"] = await obs.cache.describe() if obs.cache else {"enabled": False}
    return data


@router.get("/metrics/traces")
async def traces(last: Annotated[int, Query(ge=1, le=200)] = 20) -> dict[str, Any]:
    obs = await get_observability()
    return {"traces": obs.recorder.recent(last)}


@router.get("/cache/stats")
async def cache_stats() -> dict[str, Any]:
    obs = await get_observability()
    return await obs.cache.describe() if obs.cache else {"enabled": False}


@router.post("/cache/invalidate")
async def cache_invalidate(x_admin_token: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    expected = os.getenv("CACHE_ADMIN_TOKEN", "")
    if expected and x_admin_token != expected:
        raise HTTPException(status_code=403, detail="jeton d'administration invalide")
    obs = await get_observability()
    if obs.cache is None:
        return {"invalidated": False, "reason": "cache désactivé"}
    try:
        generation = await obs.cache.invalidate()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"Redis injoignable : {type(exc).__name__}") from exc
    return {"invalidated": True, "generation": generation}
