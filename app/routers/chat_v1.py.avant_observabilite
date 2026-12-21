"""Route SSE au format du frontend de la séance 5 : POST /api/v1/chat/stream.

Le frontend du prof (useChatStream.ts) attend des paquets JSON avec un champ ``type`` :
    status  -> {"type": "status", "step": "searching"|"reranking"|"sql"|"generating", "message": "..."}
    sources -> {"type": "sources", "citations": [ChunkCitation, ...]}
    token   -> {"type": "token", "content": "..."}
    done    -> {"type": "done", "total_latency_ms": 450, ...}

Cette route ne refait AUCUN calcul : elle traduit les événements du CopilotService de la séance 4
(retrieval, sql_rejected, sql, rows, token, done, error). La route /chat/stream de la S4 reste inchangée.
Événements en plus pour la BI : ``sql`` (requête validée) et ``rows`` (résultat), et ``error``.

Correspondance des citations : le LLM cite [1], [2]... = les EXTRAITS numérotés envoyés dans le prompt
(sections parentes dédoublonnées, voir RAGEngine.build_contexts). La citation n° i pointe donc sur
l'extrait n° i, avec le meilleur chunk de cette section (score Cross-Encoder).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sse_starlette.sse import EventSourceResponse

from app.routers.analytics_v1 import chat_hook as analytics_chat_hook
from app.services.confidence import calibrate, load_calibration

router = APIRouter(prefix="/api/v1", tags=["frontend-s5"])
logger = logging.getLogger("retailbi.api.v1")

SNIPPET_MAX_CHARS = 4000


class ChatStreamRequest(BaseModel):
    """Corps envoyé par useChatStream.ts : {prompt, session_id, top_k} (+ mode, facultatif)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    prompt: str = Field(min_length=3, max_length=500)
    session_id: str = Field(default="default-session", max_length=100)
    top_k: int = Field(default=5, ge=1, le=20, description="Nombre de sources affichées (le moteur garde son Top-5)")
    mode: Literal["auto", "sql", "doc"] = "auto"

    @field_validator("prompt")
    @classmethod
    def not_only_symbols(cls, value: str) -> str:
        if not any(ch.isalnum() for ch in value):
            raise ValueError("la question doit contenir des mots")
        return value


# --------------------------------------------------------------------------- #
# Fonctions pures (testées sans serveur)
# --------------------------------------------------------------------------- #
def normalize_score(value: Any) -> float | None:
    """Score Cross-Encoder ramené dans [0, 1].

    sentence-transformers applique déjà une sigmoïde pour bge-reranker-base (1 sortie) : la valeur est gardée.
    Si un modèle renvoie des logits bruts (hors [0, 1]), on applique la sigmoïde nous-mêmes.
    """
    if value is None:
        return None
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(score):
        return None
    if 0.0 <= score <= 1.0:
        return round(score, 4)
    return round(1.0 / (1.0 + math.exp(-score)), 4)


def _best_score(scores: dict[str, Any]) -> tuple[float | None, str]:
    """Score affiché : Cross-Encoder (calibré sur le golden si data/confidence_calibration.json existe),
    sinon cosinus (pas de reranker), sinon rien."""
    if "cross" in scores:
        raw = normalize_score(scores["cross"])
        calibration = load_calibration()
        if raw is None or calibration is None:
            return raw, "cross-encoder"
        return round(calibrate(raw, calibration), 4), "cross-encoder-calibre"
    if "cosine" in scores:
        return normalize_score(scores["cosine"]), "cosinus"
    return None, "aucun"


def _group_by_context(chunks: list[dict[str, Any]], contexts: list[str]) -> list[dict[str, Any] | None]:
    """Pour chaque extrait n° i, le premier chunk (ordre du reranker) qui l'a produit.

    1. Si les chunks portent ``parent_id`` : même dédoublonnage que RAGEngine.build_contexts.
    2. Sinon : le chunk dont le contenu ou la section apparaît dans l'extrait.
    3. Sinon : l'ordre des chunks.
    """
    result: list[dict[str, Any] | None] = [None] * len(contexts)
    if chunks and all(c.get("parent_id") for c in chunks):
        firsts: list[dict[str, Any]] = []
        seen: set[str] = set()
        for chunk in chunks:
            if chunk["parent_id"] not in seen:
                seen.add(chunk["parent_id"])
                firsts.append(chunk)
        if len(firsts) == len(contexts):
            return list(firsts)
    used: set[int] = set()
    for i, ctx in enumerate(contexts):
        for j, chunk in enumerate(chunks):
            if j in used:
                continue
            content = str(chunk.get("content") or "").strip()
            section = str(chunk.get("section") or "").strip()
            if (content and content in ctx) or (section and section in ctx):
                result[i] = chunk
                used.add(j)
                break
    for i in range(len(contexts)):
        if result[i] is None:
            free = [j for j in range(len(chunks)) if j not in used]
            if free:
                result[i] = chunks[free[0]]
                used.add(free[0])
    return result


def build_citations(chunks: list[dict[str, Any]], contexts: list[str], top_k: int = 5) -> list[dict[str, Any]]:
    """Citations au format ChunkCitation du frontend (une par extrait numéroté)."""
    citations: list[dict[str, Any]] = []
    for i, (ctx, chunk) in enumerate(zip(contexts, _group_by_context(chunks, contexts)), start=1):
        chunk = chunk or {}
        scores = dict(chunk.get("scores") or {})
        score, score_kind = _best_score(scores)
        citations.append(
            {
                "index": i,
                "chunk_id": str(chunk.get("chunk_id") or f"extrait-{i}"),
                "document_id": str(chunk.get("doc_id") or "corpus"),
                "score": score,
                "content_snippet": ctx[:SNIPPET_MAX_CHARS],
                "metadata": {
                    "kind": "document",
                    "section": chunk.get("section"),
                    "parent_id": chunk.get("parent_id"),
                    "chunk_content": chunk.get("content"),
                    "score_kind": score_kind,
                    "raw_scores": scores,
                },
            }
        )
    return citations[:top_k]


def sql_citation(
    sql: str,
    tables: list[str],
    columns: list[str],
    rows: list[list[Any]],
    synthetic: bool,
    labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    """La « source » d'une réponse chiffrée est la requête exécutée et son résultat."""
    return {
        "index": 0,
        "chunk_id": "sql",
        "document_id": "PostgreSQL (schéma retail, lecture seule)",
        "score": None,
        "content_snippet": sql,
        "metadata": {
            "kind": "sql",
            "tables": tables,
            "columns": columns,
            "rows": rows[:50],
            "row_count": len(rows),
            "synthetic": synthetic,
            "labels": labels or {},
        },
    }


def average_confidence(citations: list[dict[str, Any]]) -> float | None:
    scores = [c["score"] for c in citations if isinstance(c.get("score"), (int, float))]
    return round(sum(scores) / len(scores), 4) if scores else None


# --------------------------------------------------------------------------- #
# Chronométrage de chaque appel LLM (diagnostic de latence, séance 5)
# --------------------------------------------------------------------------- #
class TrackedLLM:
    """Enveloppe le LLM pour UNE requête : durée, délai avant le 1er morceau et attente de quota (429) par appel.

    L'attente vient de ``waited_s`` du client OpenAICompatibleLLM (S3), remis à zéro à chaque appel.
    """

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.name = getattr(inner, "name", "llm")
        self.calls: list[dict[str, float]] = []

    async def stream(self, messages: list[dict]) -> AsyncIterator[str]:
        t0 = time.perf_counter()
        first: float | None = None
        try:
            async for part in self.inner.stream(messages):
                if first is None:
                    first = time.perf_counter()
                yield part
        finally:
            end = time.perf_counter()
            self.calls.append(
                {
                    "duration_ms": round((end - t0) * 1000, 1),
                    "first_chunk_ms": round(((first or end) - t0) * 1000, 1),
                    "quota_wait_ms": round(float(getattr(self.inner, "waited_s", 0.0) or 0.0) * 1000, 1),
                }
            )


def llm_timings(calls: list[dict[str, float]], answer_kind: str) -> dict[str, float]:
    """Répartit les appels : tous sauf le dernier = écriture du SQL (ou décision SQL/doc), le dernier = réponse."""
    if not calls:
        return {}
    sql_calls, answer = calls[:-1], calls[-1]
    out = {
        "llm_calls": float(len(calls)),
        "llm_quota_wait_ms": round(sum(c["quota_wait_ms"] for c in calls), 1),
        "answer_first_chunk_ms": answer["first_chunk_ms"],
    }
    if sql_calls:
        out["sql_llm_ms"] = round(sum(c["duration_ms"] for c in sql_calls), 1)
        out["sql_llm_calls"] = float(len(sql_calls))
    return out


def with_tracking(service: Any) -> tuple[Any, TrackedLLM | None]:
    """Copie du service pour cette requête, avec le LLM chronométré (le service partagé n'est pas modifié)."""
    from app.services.text_to_sql import CopilotService

    if not isinstance(service, CopilotService):
        return service, None
    tracked = TrackedLLM(service.llm)
    return CopilotService(
        service.retrieve,
        tracked,
        service.executor,
        max_rows=service.max_rows,
        calendar=getattr(service, "calendar", None),
        planner=getattr(service, "planner", True),
    ), tracked


# --------------------------------------------------------------------------- #
# Traduction du flux de la S4
# --------------------------------------------------------------------------- #
async def translate(
    events: AsyncIterator[dict[str, Any]], top_k: int = 5, tracked: TrackedLLM | None = None
) -> AsyncIterator[dict[str, Any]]:
    started = time.perf_counter()
    citations: list[dict[str, Any]] = []
    first_token_ms: float | None = None
    sql_info: dict[str, Any] = {}
    yield {
        "type": "status",
        "step": "searching",
        "message": "Recherche hybride (Qdrant + BM25) puis reranking Cross-Encoder...",
    }
    async for event in events:
        kind = event.get("type")
        if kind == "retrieval":
            citations = build_citations(list(event.get("chunks") or []), list(event.get("contexts") or []), top_k)
            yield {"type": "sources", "citations": citations, "timings": event.get("timings", {})}
            yield {"type": "status", "step": "sql", "message": "Analyse de la question (SQL ou documentation)..."}
        elif kind == "sql_rejected":
            yield {
                "type": "status",
                "step": "sql",
                "message": f"SQL refusé (essai {event.get('attempt')}) : correction en cours...",
            }
        elif kind == "sql":
            sql_info = {"sql": event.get("sql", ""), "tables": list(event.get("tables") or [])}
            yield {"type": "sql", "sql": sql_info["sql"], "tables": sql_info["tables"]}
            yield {"type": "status", "step": "sql", "message": "Exécution sur PostgreSQL (lecture seule)..."}
        elif kind == "rows":
            columns, rows = list(event.get("columns") or []), list(event.get("rows") or [])
            synthetic = bool(event.get("synthetic"))
            yield {
                "type": "rows",
                "columns": columns,
                "rows": rows,
                "row_count": event.get("row_count", len(rows)),
                "synthetic": synthetic,
                "labels": dict(event.get("labels") or {}),
                "truncated": bool(event.get("truncated")),
            }
            if sql_info:
                citations = [
                    sql_citation(
                        sql_info["sql"], sql_info["tables"], columns, rows, synthetic, dict(event.get("labels") or {})
                    ),
                    *citations,
                ]
                yield {"type": "sources", "citations": citations}
            yield {"type": "status", "step": "generating", "message": "Rédaction de la réponse..."}
        elif kind == "token":
            if first_token_ms is None:
                first_token_ms = round((time.perf_counter() - started) * 1000, 1)
            yield {"type": "token", "content": event.get("text", "")}
        elif kind == "done":
            timings = dict(event.get("timings") or {})
            if tracked is not None:
                timings.update(llm_timings(tracked.calls, str(event.get("kind", "doc"))))
            yield {
                "type": "done",
                "total_latency_ms": timings.get("total_ms", round((time.perf_counter() - started) * 1000, 1)),
                "ttft_ms": timings.get("ttft_ms", first_token_ms),
                "answer_kind": event.get("kind", "doc"),
                "average_confidence": average_confidence(citations),
                "timings": timings,
            }
        elif kind == "error":
            yield {"type": "error", "stage": event.get("stage", "inconnu"), "message": event.get("message", "")}
            return


# --------------------------------------------------------------------------- #
# Route
# --------------------------------------------------------------------------- #
async def get_copilot_service() -> Any:
    """Même service (et même moteur RAG chargé une fois) que /chat/stream. Import tardif : pas d'import circulaire."""
    from app.main import get_service

    return await get_service()


@router.post("/chat/stream")
async def chat_stream_v1(
    body: ChatStreamRequest, request: Request, service: Annotated[Any, Depends(get_copilot_service)]
) -> EventSourceResponse:
    async def events() -> AsyncIterator[dict[str, str]]:
        run, tracked = with_tracking(service)
        try:
            packets = analytics_chat_hook(body.prompt) if body.mode != "doc" else None
            if packets is None:
                packets = translate(run.stream(body.prompt, body.mode, session_id=body.session_id), body.top_k, tracked)
            async for packet in packets:
                if await request.is_disconnected():  # bouton Stop : le navigateur a coupé, on arrête le LLM
                    logger.warning("Stop : client déconnecté, génération arrêtée (%s)", body.session_id)
                    break
                yield {"event": "message", "data": json.dumps(packet, ensure_ascii=False, default=str)}
        except asyncio.CancelledError:  # sse-starlette annule le flux dès la déconnexion
            logger.warning("Stop : client déconnecté, génération annulée (%s)", body.session_id)
            raise

    return EventSourceResponse(events(), ping=15)
