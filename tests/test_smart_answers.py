"""Réponses « plus intelligentes » : nettoyage du SQL, corrections, top N, périodes, faits calculés.

Aucun vrai LLM, aucune base : ScriptedLLM + AsyncMock. Les cas reprennent les erreurs vues chez Ranim (17/12).
"""

import datetime as dt
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from fakes_s4 import LLMCopilot, ScriptedLLM, fake_retrieve

from app.services import text_to_sql
from app.services.periods import DataCalendar
from app.services.sql_guard import SQLValidationError, validate_sql
from app.services.text_to_sql import (
    NO_SQL,
    ReaderExecutor,
    analyse_llm_sql,
    build_answer_messages,
    compute_facts,
    correction_message,
    extract_sql,
    format_number,
    load_calendar,
    with_max_tokens,
)

CAL = DataCalendar(dt.date(2018, 9, 20), dt.date(2020, 9, 22))
TOP_SQL = (
    "SELECT a.product_type_name, round(sum(f.price), 2) AS ca FROM fact_sales f JOIN dim_article a "
    "USING (article_id) WHERE f.date_key BETWEEN 20200901 AND 20200922 GROUP BY 1 ORDER BY ca DESC"
)


def executor(
    columns=("product_type_name", "ca", "part_ca_pct"),
    rows=(["Trousers", 265.0073, 18.24], ["Sweater", 171.2972, 11.79], ["Dress", 117.1478, 8.06]),
):
    ex = AsyncMock()
    ex.run.return_value = (list(columns), [list(r) for r in rows])
    return ex


async def run(service, question, mode="auto"):
    return [e async for e in service.stream(question, mode)]


def kinds(events):
    out = []
    for e in events:
        if e["type"] == "token" and out and out[-1] == "token":
            continue
        out.append(e["type"])
    return out


# --------------------------------------------------------------------------- #
# 1. Nettoyage de la sortie du LLM
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "raw",
    [
        f"```sql\n{TOP_SQL}\n```",
        f"```sql\n{TOP_SQL}",  # bloc jamais fermé (erreur « Col: 3 »)
        f"```SQL\n{TOP_SQL};\n```",
        f"```\n{TOP_SQL}\n```",
        f"Voici la requête :\n\n```sql\n{TOP_SQL}\n```\n\nElle classe les catégories.",
        f"Voici la requête :\n{TOP_SQL};\nCette requête additionne les prix.",
        f"{TOP_SQL}\n\nCette requête additionne les prix par catégorie.",
        f"<think>Il faut filtrer septembre 2020.</think>\n```sql\n{TOP_SQL}\n```",
        "<think>raisonnement coupé ```sql SELECT 1",  # balise <think> jamais fermée
        f"SQL: {TOP_SQL}",
        f"~~~sql\n{TOP_SQL}\n~~~",
    ],
)
def test_messy_llm_outputs_give_a_valid_query(raw):
    sql = extract_sql(raw)
    if raw.startswith("<think>raisonnement"):
        assert sql is None or sql == ""  # rien d'exploitable : pas de crash
        return
    assert sql is not None and sql.startswith("SELECT a.product_type_name")
    validate_sql(sql)


def test_unclosed_fence_is_detected():
    assert analyse_llm_sql(f"```sql\n{TOP_SQL}").unclosed_fence is True
    assert analyse_llm_sql(f"```sql\n{TOP_SQL}\n```").unclosed_fence is False


def test_no_sql_marker_still_works():
    assert extract_sql(NO_SQL) is None
    assert extract_sql(f"{NO_SQL} : la marge brute n'est pas calculable.") is None
    assert extract_sql("") is None


def test_string_literals_with_semicolon_are_kept():
    sql = extract_sql("```sql\nSELECT count(*) FROM dim_article WHERE prod_name = 'a;b'\n```")
    assert sql == "SELECT count(*) FROM dim_article WHERE prod_name = 'a;b'"


# --------------------------------------------------------------------------- #
# 2. Correction guidée et boucle robuste
# --------------------------------------------------------------------------- #
def test_correction_suggests_close_column():
    msg = correction_message("Colonne inconnue : customer_id.")
    assert "customer_key" in msg
    assert "bloc ```sql" in correction_message("SQL illisible : Invalid expression")


@pytest.mark.asyncio
async def test_unreadable_then_fixed_on_second_attempt():
    llm = ScriptedLLM(
        "Je vais calculer le CA par catégorie en joignant les tables.",
        f"```sql\n{TOP_SQL} LIMIT 5\n```",
        "**Trousers** est en tête.",
    )
    events = await run(
        LLMCopilot(fake_retrieve, llm, executor(), calendar=CAL),
        "Top 5 des catégories par chiffre d'affaires sur le dernier mois disponible",
    )
    assert kinds(events) == ["retrieval", "sql_rejected", "sql", "rows", "token", "done"]
    correction = llm.calls[1][-1]["content"]
    assert "illisible" in correction and "bloc ```sql" in correction


@pytest.mark.asyncio
async def test_two_corrections_are_allowed():
    llm = ScriptedLLM(
        "```sql\nSELECT customer_id FROM dim_customer\n```",
        "```sql\nSELECT t_dat FROM fact_sales\n```",
        f"```sql\n{TOP_SQL}\n```",
        "Réponse.",
    )
    events = await run(LLMCopilot(fake_retrieve, llm, executor(), calendar=CAL), "CA par catégorie")
    assert kinds(events) == ["retrieval", "sql_rejected", "sql_rejected", "sql", "rows", "token", "done"]
    # la correction repart de la question (pas d'historique qui s'allonge) et montre la dernière erreur
    assert len(llm.calls[2]) == 4 and "t_dat" in llm.calls[2][-1]["content"]


def test_current_date_is_refused():
    with pytest.raises(SQLValidationError, match="CURRENT_DATE"):
        validate_sql(
            "SELECT count(*) FROM fact_sales f JOIN dim_date d USING (date_key) "
            "WHERE d.full_date >= date_trunc('month', now())"
        )
    with pytest.raises(SQLValidationError, match="CURRENT_DATE"):
        validate_sql("SELECT count(*) FROM dim_date WHERE full_date = CURRENT_DATE")


# --------------------------------------------------------------------------- #
# 3. Périodes relatives
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_this_month_gets_exact_bounds_in_prompt():
    llm = ScriptedLLM(f"```sql\n{TOP_SQL} LIMIT 10\n```", "**Trousers** est en tête.")
    events = await run(
        LLMCopilot(fake_retrieve, llm, executor(), calendar=CAL),
        "Quelles catégories de produits rapportent le plus ce mois-ci ?",
    )
    prompt = llm.calls[0][1]["content"]
    assert "date_key BETWEEN 20200901 AND 20200922" in prompt
    assert "2020-09-22" in llm.calls[0][0]["content"]  # calendrier dans le prompt système
    answer_prompt = llm.calls[1][1]["content"]
    assert "Période analysée : dernier mois disponible : septembre 2020 (partiel" in answer_prompt
    assert events[-1]["period"].startswith("dernier mois disponible")


@pytest.mark.asyncio
async def test_no_sql_on_a_period_question_is_retried_once():
    llm = ScriptedLLM(NO_SQL, f"```sql\n{TOP_SQL} LIMIT 10\n```", "**Trousers** est en tête.")
    events = await run(
        LLMCopilot(fake_retrieve, llm, executor(), calendar=CAL),
        "Quelles catégories de produits rapportent le plus ce mois-ci ?",
    )
    assert kinds(events) == ["retrieval", "sql", "rows", "token", "done"]
    assert "La base contient bien des ventes" in llm.calls[1][-1]["content"]


@pytest.mark.asyncio
async def test_non_computable_kpi_stays_documentary_after_the_retry():
    llm = ScriptedLLM(NO_SQL, NO_SQL, "La marge brute n'est pas calculable [1].")
    ex = executor()
    events = await run(LLMCopilot(fake_retrieve, llm, ex, calendar=CAL), "Quelle est la marge brute ce mois-ci ?")
    assert kinds(events) == ["retrieval", "token", "done"] and events[-1]["kind"] == "doc"
    ex.run.assert_not_awaited()


@pytest.mark.asyncio
async def test_definition_question_is_not_retried():
    llm = ScriptedLLM(NO_SQL, "Un panier est un couple client-jour [1].")
    await run(LLMCopilot(fake_retrieve, llm, executor(), calendar=CAL), "Comment définit-on le panier moyen ?")
    assert len(llm.calls) == 2


@pytest.mark.asyncio
async def test_period_outside_data_is_answered_without_llm():
    llm = ScriptedLLM()
    ex = executor()
    events = await run(LLMCopilot(fake_retrieve, llm, ex, calendar=CAL), "Quelles sont les ventes d'octobre 2020 ?")
    assert kinds(events) == ["retrieval", "token", "done"]
    assert "aucune vente" in events[-1]["answer"] and "22/09/2020" in events[-1]["answer"]
    assert llm.calls == [] and not ex.run.await_count


@pytest.mark.asyncio
async def test_stock_questions_keep_the_stock_calendar():
    llm = ScriptedLLM(
        "```sql\nSELECT count(*) AS ruptures FROM fact_stock WHERE stock_units = 0 AND date_key = "
        "(SELECT max(date_key) FROM fact_stock)\n```",
        "12 ruptures (stock synthétique).",
    )
    await run(
        LLMCopilot(fake_retrieve, llm, executor(("ruptures",), ([12],)), calendar=CAL),
        "Combien d'articles ont un stock à zéro la dernière semaine disponible du stock ?",
    )
    assert "Période demandée" not in llm.calls[0][1]["content"]


# --------------------------------------------------------------------------- #
# 4. LIMIT du « top N »
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_top_without_number_is_capped_to_10():
    llm = ScriptedLLM(f"```sql\n{TOP_SQL} LIMIT 50\n```", "Réponse.")
    ex = executor()
    events = await run(
        LLMCopilot(fake_retrieve, llm, ex, calendar=CAL),
        "Quelles catégories de produits ont rapporté le plus en septembre 2020 ?",
    )
    sql_event = next(e for e in events if e["type"] == "sql")
    assert sql_event["limit"] == 10 and sql_event["sql"].endswith("LIMIT 10")
    assert "top 10" in sql_event["limit_reason"]
    ex.run.assert_awaited_once_with(sql_event["sql"])


@pytest.mark.asyncio
async def test_top_n_missing_limit_gets_n():
    llm = ScriptedLLM(f"```sql\n{TOP_SQL}\n```", "Réponse.")
    events = await run(
        LLMCopilot(fake_retrieve, llm, executor(), calendar=CAL),
        "Top 5 des catégories par chiffre d'affaires sur le dernier mois disponible",
    )
    assert next(e for e in events if e["type"] == "sql")["limit"] == 5


@pytest.mark.asyncio
async def test_series_are_not_capped():
    sql = (
        "SELECT d.month, count(*) AS units FROM fact_sales f JOIN dim_date d USING (date_key) "
        "WHERE d.year = 2019 GROUP BY 1 ORDER BY 1 LIMIT 50"
    )
    llm = ScriptedLLM(f"```sql\n{sql}\n```", "Réponse.")
    events = await run(
        LLMCopilot(fake_retrieve, llm, executor(("month", "units"), ([1, 5], [2, 6])), calendar=CAL),
        "Combien d'articles ont été vendus chaque mois de 2019 ?",
    )
    assert next(e for e in events if e["type"] == "sql")["limit"] == 50


# --------------------------------------------------------------------------- #
# 5. Formulation de la réponse
# --------------------------------------------------------------------------- #
def test_numbers_are_rounded_before_the_llm():
    assert format_number(265.0073) == "265"
    assert format_number(17.2972) == "17,3"
    assert format_number(0.050834) == "0,0508"
    assert format_number(18.2449, "part_ca_pct") == "18,2 %"
    assert format_number(1568256) == "1 568 256"
    content = build_answer_messages(
        "q", "SELECT ...", ["product_type_name", "ca"], [["Trousers", 265.0073]], 1, calendar=CAL
    )[1]["content"]
    assert "265,0073" not in content and '"Chiffre d\'affaires": "265"' in content
    assert "product_type_name" not in content and "SELECT" not in content  # ni colonne ni requête pour le LLM
    assert "toute la période des données (du 20/09/2018 au 22/09/2020)" in content


def test_facts_for_a_ranking():
    facts = compute_facts(
        ["product_type_name", "ca", "part_ca_pct"],
        [["Trousers", 265.0073, 18.24], ["Sweater", 171.2972, 11.79], ["Dress", 117.1478, 8.06]],
        limit=3,
    )
    text = " ".join(facts)
    assert "1er : Trousers (265) ; 2e : Sweater (171)" in text and "1,5 fois" in text
    assert "Les 3 premiers cumulent 38,1 %" in text
    assert "limité aux 3 premières lignes" in text


def test_facts_for_a_time_series():
    facts = compute_facts(["week_start_date", "units"], [["2020-08-31", 100], ["2020-09-07", 80], ["2020-09-14", 120]])
    assert facts[0] == "units passe de 100 (2020-08-31) à 120 (2020-09-14) : +20,0 %."
    assert facts[1] == "Maximum de units : 120 (2020-09-14)."


def test_close_competitors_are_compared_in_percent():
    facts = compute_facts(["product_type_name", "ca"], [["Jacket", 23.9], ["Blazer", 23.4]])
    assert facts == ["1er : Jacket (23,9) ; 2e : Blazer (23,4) ; le 1er devance le 2e de 2,1 %."]


def test_no_facts_for_a_single_value():
    assert compute_facts(["units"], [[1568256]]) == []


def test_answer_prompt_asks_for_ca_not_index():
    prompt = text_to_sql.ANSWER_SYSTEM_PROMPT
    assert "« chiffre d'affaires » (jamais « CA »)" in prompt and "H&M" not in prompt


# --------------------------------------------------------------------------- #
# 6. Plomberie : jetons du SQL, calendrier lu dans la base
# --------------------------------------------------------------------------- #
class FakeClient:
    max_tokens = 500

    async def stream(self, messages):  # pragma: no cover - jamais appelé ici
        yield ""


class FakeTracked:
    def __init__(self, inner):
        self.inner, self.calls = inner, []


def test_sql_llm_gets_more_tokens_without_touching_the_shared_client():
    client = FakeClient()
    bigger = with_max_tokens(client, 1024)
    assert bigger.max_tokens == 1024 and client.max_tokens == 500
    tracked = FakeTracked(client)
    wrapped = with_max_tokens(tracked, 1024)
    assert wrapped.inner.max_tokens == 1024 and wrapped.calls is tracked.calls and tracked.inner is client
    scripted = ScriptedLLM()
    assert with_max_tokens(scripted, 1024) is scripted


@pytest.mark.asyncio
async def test_calendar_is_read_from_the_real_executor_once(monkeypatch):
    monkeypatch.setattr(text_to_sql, "_CALENDAR_CACHE", {})
    real = ReaderExecutor()
    real.run = AsyncMock(return_value=(["first_key", "last_key"], [[20180920, 20200915]]))
    cal = await load_calendar(real)
    assert cal.last == dt.date(2020, 9, 15)
    await load_calendar(real)
    real.run.assert_awaited_once()


@pytest.mark.asyncio
async def test_calendar_falls_back_to_default(monkeypatch):
    monkeypatch.setattr(text_to_sql, "_CALENDAR_CACHE", {})
    real = ReaderExecutor()
    real.run = AsyncMock(side_effect=OSError("base arrêtée"))
    assert (await load_calendar(real)).last == dt.date(2020, 9, 22)
    mock = AsyncMock()
    assert (await load_calendar(mock)).last == dt.date(2020, 9, 22)
    mock.run.assert_not_awaited()


def test_multiline_cte_with_blank_lines_is_kept_whole():
    sql = (
        "WITH mois AS (\n  SELECT a.product_type_name, sum(f.price) AS ca\n  FROM fact_sales f JOIN dim_article a "
        "USING (article_id)\n  WHERE f.date_key BETWEEN 20200901 AND 20200922\n  GROUP BY 1\n)\n\n"
        "SELECT product_type_name, round(ca, 2) AS ca\nFROM mois\n\nORDER BY ca DESC\nLIMIT 5"
    )
    assert extract_sql(f"```sql\n{sql}\n```") == sql
    assert extract_sql(f"```sql\n{sql}") == sql
    assert extract_sql(f"{sql}\n\nLa CTE regroupe le mois.") == sql


def test_extraction_bench_is_complete():
    sys.path.insert(0, str(ROOT / "scripts"))
    import bench_sql_extraction as bench

    items = bench.json.loads((ROOT / "data" / "text2sql_golden.json").read_text("utf-8"))["items"]
    refs = [i for i in items if i["id"] in ("t03", "t10", "t17", "t24", "t29")]  # échantillon : suite < 3 s
    for shape, template in bench.SHAPES.items():
        for item in refs:
            if item["sql"]:
                assert bench.ok(extract_sql(template.format(sql=item["sql"])), item["sql"]), (shape, item["id"])
