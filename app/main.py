"""API FastAPI async de RetailBI-Copilot (séance 4).

Lancer (depuis la racine du dépôt, .venv activé) :
    uvicorn app.main:app --host 127.0.0.1 --port 8000

Routes :
    GET  /health        état de PostgreSQL, Qdrant et du moteur RAG
    GET  /schema        tables et colonnes autorisées (liste blanche)
    POST /sql           exécute un SQL APRÈS validation (débogage, évaluation)
    POST /chat/stream   question -> événements SSE : retrieval, sql, rows, token..., done (ou error)
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sse_starlette.sse import EventSourceResponse

from app.schemas import ChatRequest, HealthResponse, SQLRequest, SQLResponse, serialize_event
from app.services.schema_catalog import TABLES
from app.services.sql_guard import DEFAULT_MAX_ROWS, SQLValidationError, validate_sql
from app.services.text_to_sql import CopilotService, ReaderExecutor, make_rag_retrieve

ROOT = Path(__file__).resolve().parents[1]
logger = logging.getLogger("retailbi.api")

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=True)
except ImportError:  # pragma: no cover
    pass

MAX_ROWS = int(os.getenv("SQL_MAX_ROWS", str(DEFAULT_MAX_ROWS)))


class AppState:
    """Le moteur RAG (bge-m3 + reranker) est lourd : chargé une seule fois, à la demande ou au démarrage."""

    def __init__(self) -> None:
        self.engine: Any = None
        self.service: CopilotService | None = None
        self._lock = asyncio.Lock()
        self.warmup: asyncio.Task[CopilotService] | None = None  # chargement lancé par /ready (Kubernetes)

    async def get_service(self) -> CopilotService:
        async with self._lock:
            if self.service is None:
                from app.services.rag_engine import RAGEngine

                logger.info("Chargement du moteur RAG (modèles d'embedding et de reranking)...")
                self.engine = await asyncio.to_thread(RAGEngine.from_env, with_llm=True)
                await asyncio.to_thread(self.engine.corpus)  # index BM25
                self.service = CopilotService(
                    make_rag_retrieve(self.engine), self.engine.llm, ReaderExecutor(MAX_ROWS), max_rows=MAX_ROWS
                )
                logger.info("Moteur RAG prêt.")
        return self.service


state = AppState()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if os.getenv("PRELOAD_RAG", "1") == "1":
        try:
            await state.get_service()
        except Exception:
            logger.exception("Moteur RAG non chargé au démarrage")
    yield
    from app.db.database import get_reader_engine

    try:
        await get_reader_engine().dispose()
    except Exception:  # noqa: BLE001
        logger.debug("Moteur PostgreSQL non initialisé : rien à fermer")


app = FastAPI(title="RetailBI-Copilot API", version="0.4.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()],
    allow_methods=["GET", "POST"],
    # X-Admin-Token : vidage du cache depuis l'écran Réglages ; X-Session-Id : affinité de session (Ingress K8s)
    allow_headers=["Content-Type", "X-Admin-Token", "X-Session-Id"],
)


async def get_service() -> CopilotService:
    try:
        return await state.get_service()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Moteur indisponible : {exc}") from exc


def get_executor() -> ReaderExecutor:
    return ReaderExecutor(MAX_ROWS)


async def check_postgres() -> str:
    try:
        _, rows = await asyncio.wait_for(get_executor().run("SELECT count(*) FROM dim_channel"), timeout=5)
        return "ok" if rows and rows[0][0] >= 1 else "vide"
    except Exception as exc:  # noqa: BLE001
        return f"erreur : {type(exc).__name__}"


async def check_qdrant() -> str:
    import httpx

    host = os.getenv("QDRANT_HOST", "127.0.0.1")
    port = os.getenv("QDRANT_PORT", "6333")
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            resp = await client.get(f"http://{host}:{port}/readyz")
        return "ok" if resp.status_code == 200 else f"HTTP {resp.status_code}"
    except Exception as exc:  # noqa: BLE001
        return f"erreur : {type(exc).__name__}"


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    pg, qd = await asyncio.gather(check_postgres(), check_qdrant())
    return HealthResponse(
        status="ok" if pg == "ok" and qd == "ok" else "degraded",
        postgres=pg,
        qdrant=qd,
        rag_loaded=state.service is not None,
        llm_provider=os.getenv("LLM_PROVIDER", "mistral"),
    )


@app.get("/ready", response_model=HealthResponse)
async def ready(response: Response) -> HealthResponse:
    """Sonde de disponibilité (readinessProbe Kubernetes, healthcheck Docker) : 200 seulement si PostgreSQL,
    Qdrant ET le moteur RAG sont prêts, sinon 503 (le pod ne reçoit pas de trafic, sans être redémarré).
    /health reste la sonde de vie (livenessProbe) : elle répond 200 tant que le processus tourne.
    Si le moteur n'est pas chargé (préchargement raté, Qdrant pas encore prêt), /ready relance le chargement
    en tâche de fond : le pod devient prêt de lui-même dès que ses dépendances répondent.
    """
    if state.service is None and (state.warmup is None or state.warmup.done()):
        state.warmup = asyncio.create_task(state.get_service())
        state.warmup.add_done_callback(lambda t: t.cancelled() or t.exception())  # évite « exception never retrieved »
    report = await health()
    if report.status != "ok" or not report.rag_loaded:
        response.status_code = 503
    return report


@app.get("/schema")
async def schema() -> dict[str, list[str]]:
    return {table: [c for c, _, _ in cols] for table, cols in TABLES.items()}


@app.post("/sql", response_model=SQLResponse)
async def run_sql(body: SQLRequest, executor: Annotated[ReaderExecutor, Depends(get_executor)]) -> SQLResponse:
    try:
        validated = validate_sql(body.sql, MAX_ROWS)
    except SQLValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        columns, rows = await executor.run(validated.sql)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Erreur PostgreSQL : {getattr(exc, 'orig', exc)}") from exc
    return SQLResponse(
        sql=validated.sql,
        tables=validated.tables,
        columns=columns,
        rows=rows,
        row_count=len(rows),
        limit_added=validated.limit_added,
    )


@app.post("/chat/stream")
async def chat_stream(
    body: ChatRequest, request: Request, service: Annotated[CopilotService, Depends(get_service)]
) -> EventSourceResponse:
    async def events() -> AsyncIterator[dict[str, str]]:
        async for event in service.stream(body.question, body.mode, session_id=body.session_id):
            if await request.is_disconnected():  # l'utilisateur a fermé l'onglet : on arrête le LLM
                break
            yield {"event": event["type"], "data": serialize_event(event)}

    return EventSourceResponse(events(), ping=15)


# --- Séance 5 : route du frontend au format du prof (status / sources / token / done) ---
from app.routers.chat_v1 import router as chat_v1_router  # noqa: E402

app.include_router(chat_v1_router)


# --- SHOULD HAVE : hausses (US-17), prévision (US-21), alertes (US-16) et explications (US-22) ---
from app.routers.analytics_v1 import router as analytics_router  # noqa: E402

app.include_router(analytics_router)


# --- Tracing (US-09), cache sémantique (US-10), KPI (US-19) : /api/v1/kpi, /api/v1/metrics, /api/v1/cache ---
from app.routers.insights import router as insights_router  # noqa: E402

app.include_router(insights_router)


# --- Refonte visuelle : catalogue des tables pour l'écran Data Explorer ---
from app.routers.catalog import router as catalog_router  # noqa: E402

app.include_router(catalog_router)
