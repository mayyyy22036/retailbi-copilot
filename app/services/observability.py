"""Tracing MLOps du copilote (US-09) : latence par étape, jetons, coût estimé, export Langfuse.

Chaque question produit UNE trace :
    étapes   cache_lookup, embedding, retrieval (dense + BM25 + RRF), rerank, sql_generation (LLM),
             sql_execution (PostgreSQL), synthesis (LLM de rédaction) ; plus ttft_ms et total_ms ;
    LLM      un enregistrement par appel : durée, délai du 1er morceau, jetons d'entrée / de sortie ;
    coût     jetons x prix du .env (LLM_PRICE_INPUT_PER_MTOK / LLM_PRICE_OUTPUT_PER_MTOK, en dollars par million).

Les jetons sont ESTIMÉS (nombre de caractères / TOKEN_CHARS_PER_TOKEN, 4 par défaut) : le client LLM de la S3
lit le flux SSE sans récupérer le champ « usage » du fournisseur. La trace le dit (``tokens_estimated``).

Trois destinations, indépendantes :
    1. mémoire (500 dernières traces) -> GET /api/v1/metrics et /api/v1/metrics/traces ;
    2. fichier JSONL (TRACE_FILE, logs/traces.jsonl par défaut) -> scripts/latency_report.py ;
    3. Langfuse (si LANGFUSE_HOST et LANGFUSE_SECRET_KEY sont dans le .env) via OpenTelemetry (OTLP/HTTP JSON,
       /api/public/otel/v1/traces) : l'ancienne API /api/public/ingestion n'accepte plus les traces depuis le
       16/11/2026. Envoi en tâche de fond : une panne de Langfuse ne ralentit jamais le chat.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import logging
import os
import secrets
import time
from collections import deque
from collections.abc import AsyncIterator, Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("retailbi.tracing")

STEP_NAMES = ("cache_lookup", "embedding", "retrieval", "rerank", "sql_generation", "sql_execution", "synthesis")
TARGETS = {"ttft_ms": 800.0, "total_p95_ms": 3500.0, "cache_hit_ms": 50.0}


def chars_per_token() -> float:
    try:
        return max(float(os.getenv("TOKEN_CHARS_PER_TOKEN", "4")), 1.0)
    except ValueError:
        return 4.0


def estimate_tokens(text: str) -> int:
    return 0 if not text else max(1, round(len(text) / chars_per_token()))


def messages_text(messages: Iterable[dict[str, Any]]) -> str:
    return "\n".join(str(m.get("content") or "") for m in messages)


def prices() -> tuple[float, float]:
    def read(name: str) -> float:
        try:
            return float(os.getenv(name, "0") or 0)
        except ValueError:
            return 0.0

    return read("LLM_PRICE_INPUT_PER_MTOK"), read("LLM_PRICE_OUTPUT_PER_MTOK")


def estimate_cost(input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = prices()
    return round(input_tokens / 1e6 * price_in + output_tokens / 1e6 * price_out, 8)


# --------------------------------------------------------------------------- #
# Compteur de jetons autour du client LLM
# --------------------------------------------------------------------------- #
@dataclass
class LLMUsage:
    input_tokens: int
    output_tokens: int
    duration_ms: float
    first_chunk_ms: float
    model: str


class MeteredLLM:
    """Enveloppe transparente du client LLM : compte les caractères envoyés et reçus à chaque appel.

    Se comporte comme le client enveloppé (attributs lus ET écrits transmis : max_tokens, waited_s...), et une
    copie (``copy.copy``, utilisée par with_max_tokens de text_to_sql) copie aussi le client tout en gardant la
    même liste ``usage`` : les appels faits avec la copie sont bien comptés.
    """

    _own = ("inner", "usage")

    def __init__(self, inner: Any, usage: list[LLMUsage] | None = None) -> None:
        object.__setattr__(self, "inner", inner)
        object.__setattr__(self, "usage", usage if usage is not None else [])

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "inner"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in self._own:
            object.__setattr__(self, name, value)
        else:
            setattr(self.inner, name, value)

    def __copy__(self) -> MeteredLLM:
        return MeteredLLM(copy.copy(self.inner), self.usage)

    async def stream(self, messages: list[dict[str, Any]]) -> AsyncIterator[str]:
        t0 = time.perf_counter()
        first: float | None = None
        out: list[str] = []
        try:
            async for part in self.inner.stream(messages):
                if first is None:
                    first = time.perf_counter()
                out.append(part)
                yield part
        finally:
            end = time.perf_counter()
            self.usage.append(
                LLMUsage(
                    input_tokens=estimate_tokens(messages_text(messages)),
                    output_tokens=estimate_tokens("".join(out)),
                    duration_ms=round((end - t0) * 1000, 1),
                    first_chunk_ms=round(((first or end) - t0) * 1000, 1),
                    model=str(getattr(self.inner, "model", None) or getattr(self.inner, "name", "llm")),
                )
            )


# --------------------------------------------------------------------------- #
# Trace
# --------------------------------------------------------------------------- #
def new_trace_id() -> str:
    return secrets.token_hex(16)


@dataclass
class Trace:
    trace_id: str
    started_at: float
    question: str
    mode: str = "auto"
    session_id: str | None = None
    status: str = "ok"  # ok | error | cancelled
    error_stage: str | None = None
    answer_kind: str | None = None
    cache: dict[str, Any] = field(default_factory=dict)
    steps: dict[str, float] = field(default_factory=dict)
    ttft_ms: float | None = None
    total_ms: float | None = None
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    tokens_estimated: bool = True
    cost_usd: float = 0.0
    model: str | None = None
    sql: str | None = None
    row_count: int | None = None
    answer: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def usage(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "estimated": self.tokens_estimated,
            "cost_usd": self.cost_usd,
            "model": self.model,
        }

    def summary(self) -> dict[str, Any]:
        data = asdict(self)
        data["answer"] = self.answer[:300]
        data["sql"] = (self.sql or "")[:1000] or None
        return data


def _f(value: Any) -> float | None:
    try:
        return None if value is None else round(float(value), 1)
    except (TypeError, ValueError):
        return None


def steps_from_timings(
    retrieval: dict[str, Any],
    done: dict[str, Any],
    llm: list[LLMUsage],
    cache_lookup_ms: float | None,
    cache_embed_ms: float | None,
) -> dict[str, float]:
    """Latence par étape à partir des chronos déjà mesurés par le RAG (S3) et le CopilotService (S4).

    embedding : encodage de la question (par le cache si actif, sinon par la recherche dense) ;
    sql_generation / synthesis : tous les appels LLM sauf le dernier / le dernier (même règle que llm_timings S5).
    """
    steps: dict[str, float] = {}
    if cache_lookup_ms is not None:
        steps["cache_lookup"] = round(max(cache_lookup_ms - (cache_embed_ms or 0.0), 0.0), 1)
    encode = (_f(retrieval.get("encode_ms")) or 0.0) + (cache_embed_ms or 0.0)
    if retrieval or cache_embed_ms:
        steps["embedding"] = round(encode, 1)
    parts = [_f(retrieval.get(k)) for k in ("dense_ms", "sparse_ms", "rrf_ms")]
    if any(p is not None for p in parts):
        steps["retrieval"] = round(sum(p or 0.0 for p in parts), 1)
    if _f(retrieval.get("rerank_ms")) is not None:
        steps["rerank"] = _f(retrieval.get("rerank_ms")) or 0.0
    if len(llm) > 1:
        steps["sql_generation"] = round(sum(c.duration_ms for c in llm[:-1]), 1)
    if _f(done.get("sql_exec_ms")) is not None:
        steps["sql_execution"] = _f(done.get("sql_exec_ms")) or 0.0
    answer_ms = _f(done.get("answer_ms"))
    if answer_ms is not None:
        steps["synthesis"] = answer_ms
    elif llm:
        steps["synthesis"] = llm[-1].duration_ms
    return steps


def fill_usage(trace: Trace, llm: list[LLMUsage]) -> None:
    trace.llm_calls = [
        {"name": "sql_generation" if i < len(llm) - 1 else "synthesis", **asdict(call)} for i, call in enumerate(llm)
    ]
    trace.input_tokens = sum(c.input_tokens for c in llm)
    trace.output_tokens = sum(c.output_tokens for c in llm)
    trace.cost_usd = estimate_cost(trace.input_tokens, trace.output_tokens)
    trace.model = llm[-1].model if llm else trace.model


# --------------------------------------------------------------------------- #
# Agrégats (GET /api/v1/metrics)
# --------------------------------------------------------------------------- #
def percentile(values: list[float], q: float) -> float | None:
    """Percentile par interpolation linéaire (même définition que numpy.percentile par défaut)."""
    data = sorted(v for v in values if v is not None)
    if not data:
        return None
    pos = (len(data) - 1) * q / 100
    low = int(pos)
    high = min(low + 1, len(data) - 1)
    return round(data[low] + (data[high] - data[low]) * (pos - low), 1)


def _pcts(values: list[float]) -> dict[str, float | None]:
    return {"p50": percentile(values, 50), "p95": percentile(values, 95), "n": len(values)}


def aggregate(traces: list[dict[str, Any]]) -> dict[str, Any]:
    done = [t for t in traces if t.get("status") == "ok"]
    hits = [t for t in done if (t.get("cache") or {}).get("hit")]
    misses = [t for t in done if not (t.get("cache") or {}).get("hit")]

    def col(items: list[dict[str, Any]], key: str) -> list[float]:
        return [float(t[key]) for t in items if t.get(key) is not None]

    steps = {
        name: _pcts([float(t["steps"][name]) for t in misses if name in (t.get("steps") or {})]) for name in STEP_NAMES
    }
    steps["cache_lookup"] = _pcts(
        [float(t["steps"]["cache_lookup"]) for t in done if "cache_lookup" in (t.get("steps") or {})]
    )
    ttft_all = col(done, "ttft_ms")
    total_all = col(done, "total_ms")
    p95_total = percentile(total_all, 95)
    p50_ttft = percentile(ttft_all, 50)
    return {
        "requests": len(traces),
        "ok": len(done),
        "errors": sum(1 for t in traces if t.get("status") == "error"),
        "cancelled": sum(1 for t in traces if t.get("status") == "cancelled"),
        "cache_hit_rate": round(len(hits) / len(done), 4) if done else None,
        "ttft_ms": _pcts(ttft_all),
        "total_ms": _pcts(total_all),
        "ttft_ms_hits": _pcts(col(hits, "ttft_ms")),
        "ttft_ms_misses": _pcts(col(misses, "ttft_ms")),
        "total_ms_hits": _pcts(col(hits, "total_ms")),
        "total_ms_misses": _pcts(col(misses, "total_ms")),
        "steps": steps,
        "tokens": {
            "input": sum(int(t.get("input_tokens") or 0) for t in traces),
            "output": sum(int(t.get("output_tokens") or 0) for t in traces),
            "estimated": True,
        },
        "cost_usd": round(sum(float(t.get("cost_usd") or 0) for t in traces), 6),
        "price_per_mtok": dict(zip(("input", "output"), prices())),
        "targets": TARGETS,
        "meets": {
            "ttft_p50": None if p50_ttft is None else p50_ttft < TARGETS["ttft_ms"],
            "total_p95": None if p95_total is None else p95_total < TARGETS["total_p95_ms"],
        },
    }


# --------------------------------------------------------------------------- #
# Export Langfuse (OpenTelemetry OTLP/HTTP JSON)
# --------------------------------------------------------------------------- #
def _attr(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, default=str)
    return {"key": key, "value": {"stringValue": value}}


def iso_utc(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, tz=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _ns(seconds: float) -> str:
    return str(int(seconds * 1e9))


def otlp_payload(trace: Trace, log_io: bool = True, service_name: str = "retailbi-api") -> dict[str, Any]:
    """Une trace -> requête OTLP JSON : une étape racine « chat » et un enfant par étape, dans l'ordre réel.

    Les durées sont exactes (mesurées) ; les heures de début des étapes sont reconstituées en les mettant bout à
    bout depuis le début de la requête (les étapes sont séquentielles dans le CopilotService).
    """
    root_id = secrets.token_hex(8)
    start = trace.started_at
    total_s = (trace.total_ms or sum(trace.steps.values())) / 1000
    root_attrs = [
        _attr("langfuse.trace.name", "copilot-chat"),
        _attr("langfuse.observation.type", "span"),
        _attr(
            "langfuse.trace.tags",
            ["retailbi", trace.answer_kind or "inconnu", "cache-hit" if trace.cache.get("hit") else "cache-miss"],
        ),
        _attr("langfuse.trace.metadata.mode", trace.mode),
        _attr("langfuse.trace.metadata.answer_kind", trace.answer_kind or ""),
        _attr("langfuse.trace.metadata.cache_hit", bool(trace.cache.get("hit"))),
        _attr("langfuse.trace.metadata.ttft_ms", float(trace.ttft_ms or 0.0)),
        _attr("langfuse.trace.metadata.total_ms", float(trace.total_ms or 0.0)),
        _attr("langfuse.trace.metadata.tokens_estimated", trace.tokens_estimated),
        _attr("langfuse.observation.metadata.status", trace.status),
    ]
    if trace.session_id:
        root_attrs.append(_attr("langfuse.session.id", trace.session_id))
    if log_io:
        root_attrs += [
            _attr("langfuse.observation.input", trace.question),
            _attr("langfuse.observation.output", trace.answer[:4000]),
        ]
    spans = [
        {
            "traceId": trace.trace_id,
            "spanId": root_id,
            "name": "copilot-chat",
            "kind": 2,
            "startTimeUnixNano": _ns(start),
            "endTimeUnixNano": _ns(start + total_s),
            "attributes": root_attrs,
            "status": {"code": 2 if trace.status == "error" else 1},
        }
    ]
    llm_by_name: dict[str, list[dict[str, Any]]] = {}
    for call in trace.llm_calls:
        llm_by_name.setdefault(call["name"], []).append(call)
    cursor = start
    for name in STEP_NAMES:
        if name not in trace.steps:
            continue
        duration = trace.steps[name] / 1000
        attrs = [_attr("langfuse.observation.metadata.step", name)]
        if trace.session_id:
            attrs.append(_attr("langfuse.session.id", trace.session_id))
        calls = llm_by_name.get(name, [])
        if calls:
            tokens_in = sum(int(c["input_tokens"]) for c in calls)
            tokens_out = sum(int(c["output_tokens"]) for c in calls)
            attrs += [
                _attr("langfuse.observation.type", "generation"),
                _attr("langfuse.observation.model.name", calls[-1]["model"]),
                _attr("langfuse.observation.usage_details", {"input": tokens_in, "output": tokens_out}),
                _attr("langfuse.observation.cost_details", {"total": estimate_cost(tokens_in, tokens_out)}),
                _attr("langfuse.observation.metadata.llm_calls", len(calls)),
                _attr("langfuse.observation.metadata.tokens_estimated", True),
                _attr(
                    "langfuse.observation.completion_start_time", iso_utc(cursor + calls[0]["first_chunk_ms"] / 1000)
                ),
            ]
        else:
            attrs.append(_attr("langfuse.observation.type", "span"))
        if name == "sql_execution" and trace.sql and log_io:
            attrs += [
                _attr("langfuse.observation.input", trace.sql),
                _attr("langfuse.observation.metadata.row_count", int(trace.row_count or 0)),
            ]
        spans.append(
            {
                "traceId": trace.trace_id,
                "spanId": secrets.token_hex(8),
                "parentSpanId": root_id,
                "name": name,
                "kind": 1,
                "startTimeUnixNano": _ns(cursor),
                "endTimeUnixNano": _ns(cursor + duration),
                "attributes": attrs,
                "status": {"code": 1},
            }
        )
        cursor += duration
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": [_attr("service.name", service_name)]},
                "scopeSpans": [{"scope": {"name": "retailbi.observability", "version": "1.0"}, "spans": spans}],
            }
        ]
    }


@dataclass
class LangfuseConfig:
    host: str
    secret_key: str
    public_key: str = ""
    project_id: str = ""
    auth: str = "bearer"
    log_io: bool = True
    timeout_s: float = 3.0

    @classmethod
    def from_env(cls) -> LangfuseConfig | None:
        host = os.getenv("LANGFUSE_HOST", "").rstrip("/")
        secret = os.getenv("LANGFUSE_SECRET_KEY", "")
        if not host or not secret or os.getenv("LANGFUSE_ENABLED", "1") != "1":
            return None
        return cls(
            host=host,
            secret_key=secret,
            public_key=os.getenv("LANGFUSE_PUBLIC_KEY", ""),
            project_id=os.getenv("LANGFUSE_PROJECT_ID", ""),
            auth=os.getenv("LANGFUSE_AUTH", "bearer").lower(),
            log_io=os.getenv("LANGFUSE_LOG_IO", "1") == "1",
        )

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "x-langfuse-ingestion-version": "4"}
        if self.auth == "basic":
            token = base64.b64encode(f"{self.public_key}:{self.secret_key}".encode()).decode()
            headers["Authorization"] = f"Basic {token}"
        else:
            headers["Authorization"] = f"Bearer {self.secret_key}"
        if self.project_id:
            headers["langfuse-project-id"] = self.project_id
        return headers


class LangfuseExporter:
    def __init__(self, config: LangfuseConfig, transport: Any = None) -> None:
        self.config = config
        self.transport = transport  # httpx.MockTransport dans les tests
        self.sent = 0
        self.failed = 0
        self.last_error: str | None = None

    @property
    def endpoint(self) -> str:
        return f"{self.config.host}/api/public/otel/v1/traces"

    async def export(self, trace: Trace) -> bool:
        import httpx

        payload = otlp_payload(trace, self.config.log_io)
        try:
            async with httpx.AsyncClient(timeout=self.config.timeout_s, transport=self.transport) as client:
                resp = await client.post(self.endpoint, json=payload, headers=self.config.headers())
            if resp.status_code >= 300:
                raise RuntimeError(f"HTTP {resp.status_code} : {resp.text[:200]}")
        except Exception as exc:  # noqa: BLE001 - Langfuse ne doit jamais casser le chat
            self.failed += 1
            self.last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
            logger.warning("Export Langfuse impossible : %s", self.last_error)
            return False
        self.sent += 1
        return True

    def status(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "endpoint": self.endpoint,
            "sent": self.sent,
            "failed": self.failed,
            "last_error": self.last_error,
        }


# --------------------------------------------------------------------------- #
# Enregistreur
# --------------------------------------------------------------------------- #
class TraceRecorder:
    def __init__(self, maxlen: int = 500, path: Path | None = None, exporter: LangfuseExporter | None = None) -> None:
        self.traces: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self.path = path
        self.exporter = exporter
        self._tasks: set[asyncio.Task[Any]] = set()

    @classmethod
    def from_env(cls) -> TraceRecorder:
        raw = os.getenv("TRACE_FILE", "logs/traces.jsonl")
        path = None if raw.lower() in ("", "0", "none", "off") else Path(raw)
        config = LangfuseConfig.from_env()
        return cls(path=path, exporter=LangfuseExporter(config) if config else None)

    def record(self, trace: Trace) -> None:
        """Synchrone (utilisable même quand le flux est annulé par le bouton Stop) ; Langfuse en tâche de fond."""
        summary = trace.summary()
        self.traces.append(summary)
        if self.path is not None:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(summary, ensure_ascii=False, default=str) + "\n")
            except OSError as exc:
                logger.warning("Trace non écrite dans %s : %s", self.path, exc)
        if self.exporter is not None:
            try:
                task = asyncio.get_running_loop().create_task(self.exporter.export(trace))
            except RuntimeError:  # pas de boucle (script) : on n'exporte pas
                return
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def flush(self) -> None:
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def recent(self, last: int = 20) -> list[dict[str, Any]]:
        return list(self.traces)[-last:][::-1]

    def metrics(self, last: int = 200) -> dict[str, Any]:
        data = aggregate(list(self.traces)[-last:])
        data["langfuse"] = self.exporter.status() if self.exporter else {"enabled": False}
        data["trace_file"] = str(self.path) if self.path else None
        return data
