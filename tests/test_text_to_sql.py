"""Tests du service Text-to-SQL : le LLM et la base sont simulés (AsyncMock), aucun appel réseau."""

import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from fakes_s4 import FailingLLM, LLMCopilot, ScriptedLLM, fake_retrieve

from app.services.text_to_sql import (
    NO_SQL,
    build_answer_messages,
    extract_sql,
    to_jsonable,
)

GOOD_SQL = (
    "```sql\nSELECT a.colour_group_name, count(*) AS units FROM fact_sales f "
    "JOIN dim_article a USING (article_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 3\n```"
)


def make_executor(columns=("colour_group_name", "units"), rows=(["Black", 120], ["White", 80])):
    executor = AsyncMock()
    executor.run.return_value = (list(columns), [list(r) for r in rows])
    return executor


async def run(service, question="Quelles couleurs se vendent le plus ?", mode="auto"):
    return [e async for e in service.stream(question, mode)]


def types(events):
    out = []
    for e in events:
        if e["type"] == "token":
            if out[-1:] != ["token"]:
                out.append("token")
        else:
            out.append(e["type"])
    return out


def test_extract_sql():
    assert extract_sql(GOOD_SQL).startswith("SELECT a.colour_group_name")
    assert extract_sql("SELECT 1 FROM dim_date") == "SELECT 1 FROM dim_date"
    assert extract_sql(NO_SQL) is None
    assert extract_sql("") is None


def test_to_jsonable():
    import datetime as dt
    from decimal import Decimal

    assert to_jsonable(Decimal("0.0508")) == pytest.approx(0.0508)
    assert to_jsonable(dt.date(2020, 9, 22)) == "2020-09-22"
    assert to_jsonable("Black") == "Black"


def test_answer_prompt_caps_rows_sent_to_llm():
    rows = [[f"c{i}", i] for i in range(100)]
    content = build_answer_messages("q", "SELECT ...", ["c", "n"], rows, 100)[1]["content"]
    assert "c29" in content and "c30" not in content and "30 premières sur 100" in content


@pytest.mark.asyncio
async def test_sql_question_streams_all_events_in_order():
    llm = ScriptedLLM(GOOD_SQL, "Black arrive en tête avec 120 unités.")
    executor = make_executor()
    events = await run(LLMCopilot(fake_retrieve, llm, executor))
    assert types(events) == ["retrieval", "sql", "rows", "token", "done"]
    sql_event = next(e for e in events if e["type"] == "sql")
    assert sql_event["tables"] == ["fact_sales", "dim_article"]
    executor.run.assert_awaited_once_with(sql_event["sql"])
    done = events[-1]
    assert done["kind"] == "sql" and done["answer"] == "Black arrive en tête avec 120 unités."
    assert {"retrieval_ms", "sql_exec_ms", "ttft_ms", "total_ms"} <= set(done["timings"])
    # le 2e appel au LLM reçoit le résultat SQL, pas les données brutes de la base
    assert "Black" in llm.calls[1][1]["content"]


@pytest.mark.asyncio
async def test_definition_question_answers_from_documents_without_sql():
    llm = ScriptedLLM(NO_SQL, "Le panier est le couple client-jour [1].")
    executor = make_executor()
    events = await run(LLMCopilot(fake_retrieve, llm, executor), "Comment calcule-t-on le panier moyen ?")
    assert types(events) == ["retrieval", "token", "done"]
    assert events[-1]["kind"] == "doc"
    executor.run.assert_not_awaited()


@pytest.mark.asyncio
async def test_dangerous_sql_is_never_executed_and_llm_gets_one_correction():
    llm = ScriptedLLM("```sql\nDELETE FROM fact_sales\n```", GOOD_SQL, "Réponse.")
    executor = make_executor()
    events = await run(LLMCopilot(fake_retrieve, llm, executor))
    assert types(events) == ["retrieval", "sql_rejected", "sql", "rows", "token", "done"]
    executor.run.assert_awaited_once()
    assert "DELETE" not in executor.run.await_args.args[0]
    assert "refusée" in llm.calls[1][-1]["content"]


@pytest.mark.asyncio
async def test_three_rejections_end_with_an_error_event():
    llm = ScriptedLLM(
        "```sql\nDROP TABLE fact_sales\n```",
        "```sql\nSELECT postal_code FROM dim_customer\n```",
        "```sql\nSELECT customer_id FROM dim_customer\n```",
    )
    executor = make_executor()
    events = await run(LLMCopilot(fake_retrieve, llm, executor))
    assert types(events) == ["retrieval", "sql_rejected", "sql_rejected", "sql_rejected", "error"]
    assert events[-1]["stage"] == "sql"
    executor.run.assert_not_awaited()


@pytest.mark.asyncio
async def test_postgres_error_triggers_a_correction():
    llm = ScriptedLLM(GOOD_SQL, GOOD_SQL, "Réponse.")
    executor = make_executor()
    executor.run.side_effect = [
        RuntimeError('column reference "article_id" is ambiguous'),
        (["colour_group_name", "units"], [["Black", 1]]),
    ]
    events = await run(CopilotService(fake_retrieve, llm, executor))
    assert types(events) == ["retrieval", "sql_rejected", "sql", "rows", "token", "done"]
    assert "ambiguous" in events[1]["reason"]


@pytest.mark.asyncio
async def test_stock_results_are_flagged_synthetic():
    sql = "```sql\nSELECT article_id, stock_units FROM fact_stock ORDER BY 2 LIMIT 5\n```"
    llm = ScriptedLLM(sql, "Stock synthétique : ...")
    events = await run(LLMCopilot(fake_retrieve, llm, make_executor(("article_id", "stock_units"), ([1, 0],))))
    rows = next(e for e in events if e["type"] == "rows")
    assert rows["synthetic"] is True


@pytest.mark.asyncio
async def test_doc_mode_skips_sql_generation():
    llm = ScriptedLLM("Définition [1].")
    executor = make_executor()
    events = await run(LLMCopilot(fake_retrieve, llm, executor), mode="doc")
    assert types(events) == ["retrieval", "token", "done"]
    assert len(llm.calls) == 1


@pytest.mark.asyncio
async def test_sql_mode_refuses_non_data_question():
    llm = ScriptedLLM(NO_SQL)
    events = await run(LLMCopilot(fake_retrieve, llm, make_executor()), mode="sql")
    assert types(events) == ["retrieval", "error"]


@pytest.mark.asyncio
async def test_llm_failure_becomes_an_error_event():
    events = await run(LLMCopilot(fake_retrieve, FailingLLM(), make_executor()))
    assert types(events) == ["retrieval", "error"]
    assert events[-1]["stage"] == "llm"


@pytest.mark.asyncio
async def test_retrieval_failure_becomes_an_error_event():
    retrieve = AsyncMock(side_effect=RuntimeError("Qdrant injoignable"))
    events = await run(LLMCopilot(retrieve, ScriptedLLM(), make_executor()))
    assert types(events) == ["error"] and events[0]["stage"] == "retrieval"


@pytest.mark.asyncio
async def test_database_down_is_an_error_not_a_correction():
    llm = ScriptedLLM(GOOD_SQL)
    executor = make_executor()
    executor.run.side_effect = ConnectionRefusedError("Connect call failed")
    events = await run(LLMCopilot(fake_retrieve, llm, executor))
    assert types(events) == ["retrieval", "error"]
    assert events[-1]["stage"] == "database" and len(llm.calls) == 1


def test_eval_comparison_ignores_row_and_column_order_and_rounding():
    import importlib.util

    spec = importlib.util.spec_from_file_location("eval_t2s", ROOT / "scripts" / "eval_text2sql.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.same_result([["Black", 120], ["White", 80]], [[80, "White"], [120.0, "Black"]])
    assert mod.same_result([[0.051234]], [[0.0512]])
    assert not mod.same_result([["Black", 120]], [["Black", 121]])
    assert not mod.same_result([["Black", 120]], [["Black", 120], ["White", 80]])


def test_golden_text2sql_references_are_valid_sql():
    import json

    from app.services.sql_guard import validate_sql

    data = json.loads((ROOT / "data" / "text2sql_golden.json").read_text(encoding="utf-8"))
    ids = [it["id"] for it in data["items"]]
    assert len(ids) == len(set(ids)) >= 20
    for item in data["items"]:
        if item["sql"] is not None:
            validate_sql(item["sql"])


def test_rag_adapter_formats_engine_output():
    import asyncio
    from types import SimpleNamespace

    from app.services.text_to_sql import make_rag_retrieve

    chunk = SimpleNamespace(chunk_id="c1", doc_id="d1", section="Panier", content="txt", scores={"cross": 0.912345})
    engine = SimpleNamespace(
        retrieve=lambda q: SimpleNamespace(reranked=[chunk], timings={"retrieval_ms": 10.04}),
        build_contexts=lambda chunks: ["## Panier\n\ntxt"],
    )
    out = asyncio.run(make_rag_retrieve(engine)("question"))
    assert out["chunks"][0]["scores"] == {"cross": 0.9123}
    assert out["contexts"] == ["## Panier\n\ntxt"] and out["timings"] == {"retrieval_ms": 10.0}
