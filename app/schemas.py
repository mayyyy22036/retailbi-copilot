"""DTO Pydantic v2 de l'API RetailBI-Copilot."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(
        min_length=3, max_length=500, examples=["Quelles couleurs se vendent le plus depuis 8 semaines ?"]
    )
    session_id: str | None = Field(default=None, max_length=100, description="conversation (questions de suivi)")
    mode: Literal["auto", "sql", "doc"] = Field(
        default="auto",
        description="auto : le LLM choisit SQL ou documentation ; sql : chiffres seulement ; doc : RAG seul",
    )

    @field_validator("question")
    @classmethod
    def not_only_symbols(cls, value: str) -> str:
        if not any(ch.isalnum() for ch in value):
            raise ValueError("la question doit contenir des mots")
        return value


class SQLRequest(BaseModel):
    """Exécution directe d'un SQL (débogage, évaluation) : il passe par la MÊME validation."""

    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=6, max_length=5000)


class SQLResponse(BaseModel):
    sql: str
    tables: list[str]
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    limit_added: bool


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    postgres: str
    qdrant: str
    rag_loaded: bool
    llm_provider: str


# --- Événements SSE (documentation du contrat avec le front de la S5) ---------
class RetrievalEvent(BaseModel):
    type: Literal["retrieval"]
    chunks: list[dict[str, Any]]
    contexts: list[str]
    timings: dict[str, float]


class SQLEvent(BaseModel):
    type: Literal["sql"]
    sql: str
    tables: list[str]
    limit: int
    limit_added: bool


class SQLRejectedEvent(BaseModel):
    type: Literal["sql_rejected"]
    attempt: int
    sql: str
    reason: str


class RowsEvent(BaseModel):
    type: Literal["rows"]
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    synthetic: bool


class TokenEvent(BaseModel):
    type: Literal["token"]
    text: str


class DoneEvent(BaseModel):
    type: Literal["done"]
    answer: str
    kind: Literal["sql", "doc"]
    sql: str | None
    timings: dict[str, float]


class ErrorEvent(BaseModel):
    type: Literal["error"]
    stage: str
    message: str


EVENT_MODELS: dict[str, type[BaseModel]] = {
    "retrieval": RetrievalEvent,
    "sql": SQLEvent,
    "sql_rejected": SQLRejectedEvent,
    "rows": RowsEvent,
    "token": TokenEvent,
    "done": DoneEvent,
    "error": ErrorEvent,
}


def serialize_event(event: dict[str, Any]) -> str:
    """Valide un événement avec son modèle Pydantic puis le sérialise en JSON (cœur Rust de Pydantic v2)."""
    model = EVENT_MODELS[event["type"]]
    return model.model_validate(event).model_dump_json()
