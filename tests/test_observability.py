"""US-09 : tracing (jetons estimés, latence par étape, agrégats, export Langfuse simulé)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.services.observability import (
    LangfuseConfig,
    LangfuseExporter,
    LLMUsage,
    MeteredLLM,
    Trace,
    TraceRecorder,
    aggregate,
    estimate_cost,
    estimate_tokens,
    fill_usage,
    otlp_payload,
    percentile,
    steps_from_timings,
)


class FakeClient:
    """Client LLM simulé avec les attributs du client S3 (model, max_tokens, waited_s)."""

    def __init__(self, reply: str = "Bonjour le monde") -> None:
        self.model = "llama-test"
        self.max_tokens = 500
        self.waited_s = 0.0
        self.reply = reply

    async def stream(self, messages: list[dict[str, Any]]):  # type: ignore[no-untyped-def]
        for i in range(0, len(self.reply), 4):
            yield self.reply[i : i + 4]


async def collect(llm: Any, messages: list[dict[str, Any]]) -> str:
    return "".join([p async for p in llm.stream(messages)])


def test_token_estimate_and_cost(monkeypatch: pytest.MonkeyPatch) -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("a" * 40) == 10
    monkeypatch.setenv("LLM_PRICE_INPUT_PER_MTOK", "0.59")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_PER_MTOK", "0.79")
    assert estimate_cost(1_000_000, 1_000_000) == pytest.approx(1.38)
    monkeypatch.setenv("LLM_PRICE_INPUT_PER_MTOK", "pas un nombre")
    assert estimate_cost(1_000_000, 0) == 0.0


async def test_metered_llm_counts_and_stays_transparent() -> None:
    inner = FakeClient("x" * 40)
    metered = MeteredLLM(inner)
    out = await collect(metered, [{"role": "user", "content": "y" * 80}])
    assert out == "x" * 40
    assert metered.usage[0].input_tokens == 20 and metered.usage[0].output_tokens == 10
    assert metered.model == "llama-test" and metered.waited_s == 0.0  # attributs lus transmis
    metered.max_tokens = 900  # attribut écrit transmis au client
    assert inner.max_tokens == 900


async def test_copy_keeps_the_same_usage_list() -> None:
    """with_max_tokens (text_to_sql) copie le client avant d'augmenter max_tokens : la copie compte aussi."""
    inner = FakeClient("abcd")
    metered = MeteredLLM(inner)
    clone = copy.copy(metered)
    clone.max_tokens = 1024
    assert inner.max_tokens == 500  # le client partagé n'est pas modifié
    await collect(clone, [{"role": "user", "content": "q"}])
    assert len(metered.usage) == 1


def test_with_max_tokens_of_text_to_sql_still_works() -> None:
    from app.services.text_to_sql import with_max_tokens

    metered = MeteredLLM(FakeClient())
    bigger = with_max_tokens(metered, 2048)
    assert bigger.max_tokens == 2048 and metered.max_tokens == 500
    assert bigger.usage is metered.usage


def test_steps_from_timings_maps_every_stage() -> None:
    retrieval = {"encode_ms": 300.0, "dense_ms": 20.0, "sparse_ms": 5.0, "rrf_ms": 1.0, "rerank_ms": 800.0}
    done = {"sql_exec_ms": 400.0, "answer_ms": 1200.0}
    llm = [LLMUsage(100, 20, 1500.0, 900.0, "m"), LLMUsage(300, 120, 1200.0, 250.0, "m")]
    steps = steps_from_timings(retrieval, done, llm, cache_lookup_ms=35.0, cache_embed_ms=30.0)
    assert steps == {
        "cache_lookup": 5.0,
        "embedding": 330.0,  # encodage fait par le cache (30) + reste éventuel de la recherche (300)
        "retrieval": 26.0,
        "rerank": 800.0,
        "sql_generation": 1500.0,
        "sql_execution": 400.0,
        "synthesis": 1200.0,
    }


def test_fill_usage_names_calls() -> None:
    trace = Trace("t" * 32, 0.0, "q")
    fill_usage(trace, [LLMUsage(10, 2, 1.0, 1.0, "m"), LLMUsage(30, 8, 1.0, 1.0, "m")])
    assert [c["name"] for c in trace.llm_calls] == ["sql_generation", "synthesis"]
    assert (trace.input_tokens, trace.output_tokens, trace.model) == (40, 10, "m")


def test_percentile_matches_numpy_definition() -> None:
    import numpy as np

    values = [120.0, 340.0, 90.0, 1500.0, 800.0, 610.0]
    assert percentile(values, 95) == pytest.approx(float(np.percentile(values, 95)), abs=0.1)
    assert percentile([], 50) is None


def test_aggregate_separates_hits_and_misses() -> None:
    traces: list[dict[str, Any]] = [
        {
            "status": "ok",
            "ttft_ms": 2500.0,
            "total_ms": 4000.0,
            "cache": {"hit": False},
            "steps": {"rerank": 800.0, "synthesis": 1000.0},
            "input_tokens": 500,
            "output_tokens": 100,
            "cost_usd": 0.001,
        },
        {"status": "ok", "ttft_ms": 12.0, "total_ms": 15.0, "cache": {"hit": True}, "steps": {"cache_lookup": 3.0}},
        {"status": "error", "ttft_ms": None, "total_ms": 100.0, "cache": {}},
    ]
    agg = aggregate(traces)
    assert agg["requests"] == 3 and agg["errors"] == 1 and agg["cache_hit_rate"] == 0.5
    assert agg["ttft_ms_hits"]["p50"] == 12.0 and agg["ttft_ms_misses"]["p50"] == 2500.0
    assert agg["steps"]["rerank"]["p50"] == 800.0 and agg["steps"]["cache_lookup"]["p50"] == 3.0
    assert agg["tokens"] == {"input": 500, "output": 100, "estimated": True}
    assert agg["targets"]["ttft_ms"] == 800.0


def sample_trace() -> Trace:
    trace = Trace("0123456789abcdef0123456789abcdef", 1_700_000_000.0, "Top 5 couleurs ?", session_id="s1")
    trace.answer_kind, trace.ttft_ms, trace.total_ms = "sql", 2000.0, 3000.0
    trace.steps = {
        "embedding": 300.0,
        "rerank": 800.0,
        "sql_generation": 900.0,
        "sql_execution": 100.0,
        "synthesis": 900.0,
    }
    trace.sql, trace.row_count, trace.answer = "SELECT 1", 5, "Le noir arrive en tête."
    fill_usage(trace, [LLMUsage(400, 60, 900.0, 300.0, "llama"), LLMUsage(600, 80, 900.0, 200.0, "llama")])
    return trace


def test_otlp_payload_has_langfuse_attributes() -> None:
    payload = otlp_payload(sample_trace())
    spans = payload["resourceSpans"][0]["scopeSpans"][0]["spans"]
    root, children = spans[0], spans[1:]
    assert [s["name"] for s in children] == ["embedding", "rerank", "sql_generation", "sql_execution", "synthesis"]
    assert all(s["parentSpanId"] == root["spanId"] and s["traceId"] == root["traceId"] for s in children)
    attrs = {a["key"]: a["value"] for a in children[2]["attributes"]}
    assert attrs["langfuse.observation.type"] == {"stringValue": "generation"}
    assert json.loads(attrs["langfuse.observation.usage_details"]["stringValue"]) == {"input": 400, "output": 60}
    root_attrs = {a["key"]: a["value"] for a in root["attributes"]}
    assert root_attrs["langfuse.session.id"] == {"stringValue": "s1"}
    assert root_attrs["langfuse.observation.input"] == {"stringValue": "Top 5 couleurs ?"}
    # étapes bout à bout : la fin de l'une est le début de la suivante
    assert children[0]["endTimeUnixNano"] == children[1]["startTimeUnixNano"]


def test_otlp_payload_without_inputs_when_log_io_is_off() -> None:
    payload = otlp_payload(sample_trace(), log_io=False)
    keys = {a["key"] for s in payload["resourceSpans"][0]["scopeSpans"][0]["spans"] for a in s["attributes"]}
    assert "langfuse.observation.input" not in keys and "langfuse.observation.output" not in keys


async def test_langfuse_exporter_posts_otlp_with_headers() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    config = LangfuseConfig(host="http://localhost:3001", secret_key="sk-lf-test", project_id="retailbi")
    exporter = LangfuseExporter(config, transport=httpx.MockTransport(handler))
    assert await exporter.export(sample_trace())
    request = seen[0]
    assert request.url.path == "/api/public/otel/v1/traces"
    assert request.headers["authorization"] == "Bearer sk-lf-test"
    assert request.headers["langfuse-project-id"] == "retailbi"
    assert request.headers["x-langfuse-ingestion-version"] == "4"
    assert exporter.status()["sent"] == 1


async def test_langfuse_failure_never_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="bad key")

    config = LangfuseConfig(host="http://localhost:3001", secret_key="x", public_key="pk", auth="basic")
    exporter = LangfuseExporter(config, transport=httpx.MockTransport(handler))
    assert not await exporter.export(sample_trace())
    assert exporter.failed == 1 and "401" in (exporter.last_error or "")
    assert config.headers()["Authorization"].startswith("Basic ")


def test_langfuse_is_off_without_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGFUSE_HOST", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    assert LangfuseConfig.from_env() is None


def test_recorder_writes_jsonl_and_keeps_recent(tmp_path: Path) -> None:
    recorder = TraceRecorder(maxlen=2, path=tmp_path / "logs" / "traces.jsonl")
    for i in range(3):
        trace = sample_trace()
        trace.question = f"q{i}"
        recorder.record(trace)
    lines = (tmp_path / "logs" / "traces.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 and json.loads(lines[0])["question"] == "q0"
    assert [t["question"] for t in recorder.recent(5)] == ["q2", "q1"]
    assert recorder.metrics()["langfuse"] == {"enabled": False}
