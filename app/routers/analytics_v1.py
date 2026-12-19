"""Routes des analyses avancées (SHOULD HAVE US-16, 17, 21, 22).

    GET  /api/v1/trends                 éléments en hausse / en baisse (axe, granularité, seuil)
    GET  /api/v1/forecast               prévision quotidienne (total, article, catégorie ou couleur) + backtest
    GET  /api/v1/alerts                 alertes de rupture proche (seuil configurable), stock synthétique
    POST /api/v1/alerts/explain/stream  explication d'une alerte en SSE (même format que /api/v1/chat/stream)
    POST /api/v1/analytics/ask/stream   question libre sur hausses / prévisions / alertes, en SSE

Branchement : une ligne dans app/main.py (scripts/patch_analytics.py le fait) :
    from app.routers import analytics_v1
    app.include_router(analytics_v1.router)
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sse_starlette.sse import EventSourceResponse

from app.services.analytics.common import AXES, GRANULARITIES, ReadOnlyExecutor
from app.services.analytics.service import AnalyticsService, Packet, detect_intent

router = APIRouter(prefix="/api/v1", tags=["analyses-avancees"])
logger = logging.getLogger("retailbi.api.analytics")

AxisName = Literal["article", "couleur", "categorie", "famille", "rayon", "section", "univers", "motif", "canal"]
Granularity = Literal["jour", "semaine", "mois", "trimestre", "28j"]
assert set(AxisName.__args__) == set(AXES) and set(Granularity.__args__) == set(GRANULARITIES)  # type: ignore[attr-defined]


CHAT_INTENTS = frozenset({"forecast", "alerts", "explain_alert"})


@lru_cache(maxsize=1)
def _service() -> AnalyticsService:
    return AnalyticsService(ReadOnlyExecutor())


def get_analytics_service() -> AnalyticsService:
    return _service()


Service = Annotated[AnalyticsService, Depends(get_analytics_service)]


class StreamRequest(BaseModel):
    """Même corps que /api/v1/chat/stream : le frontend réutilise useChatStream tel quel."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    prompt: str = Field(min_length=3, max_length=500)
    session_id: str = Field(default="default-session", max_length=100)
    top_k: int = Field(default=5, ge=1, le=20)
    article_id: int | None = Field(default=None, ge=1)


async def _db_call(coro: Any) -> Any:
    try:
        return await coro
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Analyse impossible")
        raise HTTPException(status_code=503, detail=f"Base indisponible : {type(exc).__name__}") from exc


@router.get("/trends")
async def trends(
    service: Service,
    axis: AxisName = "article",
    granularity: Granularity = "28j",
    direction: Literal["hausse", "baisse"] = "hausse",
    min_units: Annotated[int | None, Query(ge=1, le=100_000)] = None,
    top_n: Annotated[int, Query(ge=1, le=100)] = 10,
) -> dict[str, Any]:
    result = await _db_call(service.trends(axis, granularity, direction, min_units, top_n))
    return dict(result.to_dict())


@router.get("/forecast")
async def forecast(
    service: Service,
    article_id: Annotated[int | None, Query(ge=1)] = None,
    axis: Literal["categorie", "couleur"] | None = None,
    value: Annotated[str | None, Query(max_length=100)] = None,
    horizon: Annotated[int, Query(ge=1, le=28)] = 7,
) -> dict[str, Any]:
    if (axis is None) != (value is None):
        raise HTTPException(status_code=422, detail="axis et value vont ensemble")
    view = await _db_call(service.forecast(article_id, axis, value, horizon))
    return dict(view.to_dict())


@router.get("/alerts")
async def alerts(
    service: Service,
    threshold_days: Annotated[float | None, Query(gt=0, le=90)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    refresh: bool = False,
) -> dict[str, Any]:
    snap = await _db_call(service.alerts(threshold_days, force=refresh))
    body = snap.to_dict()
    body["alerts"] = body["alerts"][:limit]
    return dict(body)


def _sse(packets: AsyncIterator[Packet], request: Request) -> EventSourceResponse:
    async def events() -> AsyncIterator[dict[str, str]]:
        try:
            async for packet in packets:
                if await request.is_disconnected():
                    break
                yield {"event": "message", "data": json.dumps(packet, ensure_ascii=False, default=str)}
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("Flux d'analyse interrompu")
            error = {"type": "error", "stage": "analyse", "message": f"{type(exc).__name__} : {exc}"}
            yield {"event": "message", "data": json.dumps(error, ensure_ascii=False)}

    return EventSourceResponse(events(), ping=15)


@router.post("/alerts/explain/stream")
async def explain_alert(body: StreamRequest, request: Request, service: Service) -> EventSourceResponse:
    intent = detect_intent(body.prompt)
    article_id = body.article_id or (intent.article_id if intent else None)
    return _sse(service.stream_explain(article_id, body.prompt), request)


@router.post("/analytics/ask/stream")
async def ask(body: StreamRequest, request: Request, service: Service) -> EventSourceResponse:
    return _sse(service.stream_ask(body.prompt), request)


def chat_hook(prompt: str) -> AsyncIterator[Packet] | None:
    """Pour /api/v1/chat/stream : renvoie le flux d'analyse pour les questions de PRÉVISION et d'ALERTE de stock,
    sinon None (copilote normal). Les questions « en hausse / tendance » restent au moteur Text-to-SQL, qui garde
    la mémoire de conversation (relances) ; elles sont servies ici par GET /api/v1/trends et /analytics/ask/stream.

    Usage dans app/routers/chat_v1.py (scripts/patch_analytics.py l'ajoute, quelle que soit l'expression du flux) :
        packets = analytics_chat_hook(body.prompt) if body.mode != "doc" else None
        if packets is None:
            packets = <flux habituel : translate(...) ou observe(...)>
    """
    intent = detect_intent(prompt)
    if intent is None or intent.kind not in CHAT_INTENTS:
        return None
    return _service().stream_ask(prompt, intent)
