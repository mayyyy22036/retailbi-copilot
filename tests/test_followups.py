"""Comparaisons de périodes et questions de suivi (« analyse ces résultats »). Sans vrai LLM ni base.

Les cas reprennent l'échange de Ranim du 17/12 : « comparer les ventes entre septembre 2020 et août 2020 » puis
« pourriez-vous analyser ces résultats ? » (qui partait en documentation : « Le corpus ne permet pas de conclure »).
"""

import datetime as dt
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tests", ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from fakes_s4 import LLMCopilot, ScriptedLLM, fake_retrieve

from app.services.conversation import STORE, ConversationStore, Turn, is_analysis_request, is_elliptic_followup
from app.services.periods import DataCalendar, previous_period, resolve_comparison, resolve_period
from app.services.text_to_sql import NO_SQL, compute_comparison_facts

CAL = DataCalendar(dt.date(2018, 9, 20), dt.date(2020, 9, 22))
COMPARE_Q = "comparer les ventes entre septembre 2020 et août 2020"
COMPARE_SQL = (
    "```sql\nSELECT CASE WHEN f.date_key BETWEEN 20200801 AND 20200831 THEN 'P1 août 2020' ELSE "
    "'P2 septembre 2020' END AS periode, count(*) AS units, round(sum(f.price), 2) AS ca, "
    "count(DISTINCT f.date_key) AS nb_jours FROM fact_sales f WHERE f.date_key BETWEEN 20200801 AND 20200831 "
    "OR f.date_key BETWEEN 20200901 AND 20200922 GROUP BY 1 ORDER BY 1\n```"
)
COMPARE_ROWS = (["P1 août 2020", 61025, 1630.5, 31], ["P2 septembre 2020", 40147, 1351.2, 22])
DRILL_SQL = (
    "```sql\nSELECT a.product_group_name, count(*) FILTER (WHERE f.date_key BETWEEN 20200801 AND 20200831) "
    "AS units_p1, count(*) FILTER (WHERE f.date_key BETWEEN 20200901 AND 20200922) AS units_p2 FROM fact_sales f "
    "JOIN dim_article a USING (article_id) WHERE f.date_key BETWEEN 20200801 AND 20200922 GROUP BY 1 "
    "ORDER BY abs(count(*) FILTER (WHERE f.date_key BETWEEN 20200901 AND 20200922) - count(*) FILTER "
    "(WHERE f.date_key BETWEEN 20200801 AND 20200831)) DESC LIMIT 10\n```"
)
DRILL_ROWS = (["Garment Upper body", 30000, 18000], ["Garment Lower body", 20000, 15000], ["Accessories", 11025, 7147])


@pytest.fixture(autouse=True)
def empty_store():
    STORE.clear()
    yield
    STORE.clear()


def executor(*results):
    ex = AsyncMock()
    ex.run.side_effect = [(list(cols), [list(r) for r in rows]) for cols, rows in results]
    return ex


async def run(service, question, session_id=None, mode="auto"):
    return [e async for e in service.stream(question, mode, session_id=session_id)]


def kinds(events):
    out = []
    for e in events:
        if not (e["type"] == "token" and out and out[-1] == "token"):
            out.append(e["type"])
    return out


# --------------------------------------------------------------------------- #
# Périodes à comparer
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("question", "expected"),
    [
        (COMPARE_Q, ((20200801, 20200831), (20200901, 20200922))),
        ("Ventes de ce mois-ci par rapport au mois dernier", ((20200801, 20200831), (20200901, 20200922))),
        ("CA de septembre 2020 par rapport au mois précédent", ((20200801, 20200831), (20200901, 20200922))),
        ("Compare le CA 2019 vs 2020", ((20190101, 20191231), (20200101, 20200922))),
        ("Combien de ventes en septembre 2020 ?", None),
        ("Comment évoluent les ventes sur les 4 dernières semaines ?", None),
        ("Quelles catégories rapportent le plus ce mois-ci ?", None),
    ],
)
def test_resolve_comparison(question, expected):
    found = resolve_comparison(question, CAL)
    got = None if found is None else tuple((p.start_key, p.end_key) for p in found)
    assert got == expected


def test_previous_period():
    sept = resolve_period("septembre 2020", CAL)
    assert sept is not None
    before = previous_period(sept, CAL)
    assert before is not None and (before.start_key, before.end_key) == (20200801, 20200831)
    week = resolve_period("cette semaine", CAL)
    assert week is not None
    prev = previous_period(week, CAL)
    assert prev is not None and (prev.start_key, prev.end_key) == (20200919, 20200920)


# --------------------------------------------------------------------------- #
# Faits de comparaison (calculés en Python)
# --------------------------------------------------------------------------- #
def test_comparison_facts_give_variation_and_per_day():
    facts = compute_comparison_facts(["periode", "units", "ca", "nb_jours"], [list(r) for r in COMPARE_ROWS])
    text = "\n".join(facts)
    assert "units : 61 025 (P1 août 2020) -> 40 147 (P2 septembre 2020) : -34,2 % (recul)." in text
    assert "units par jour : 1 969 -> 1 825 : -7,3 % (recul)." in text
    assert "ca : 1 630 (P1 août 2020) -> 1 351 (P2 septembre 2020) : -17,1 % (recul)." in text
    assert "31 jours contre 22" in text


def test_comparison_facts_rows_in_reverse_order():
    rows = [list(COMPARE_ROWS[1]), list(COMPARE_ROWS[0])]
    assert "-34,2 % (recul)" in compute_comparison_facts(["periode", "units", "ca", "nb_jours"], rows)[0]


def test_drill_down_facts_give_contributions():
    comparison = resolve_comparison(COMPARE_Q, CAL)
    facts = compute_comparison_facts(
        ["product_group_name", "units_p1", "units_p2"], [list(r) for r in DRILL_ROWS], comparison
    )
    text = "\n".join(facts)
    assert "units total (3 segments affichés) : 61 025 (P1 août 2020) -> 40 147 (P2 septembre 2020)" in text
    assert "Garment Upper body : units 30 000 -> 18 000 (-40,0 % (recul)), soit 57,5 % de l'écart" in text
    assert "units par jour" in text


# --------------------------------------------------------------------------- #
# Détection des suites
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("question", "analysis", "elliptic"),
    [
        ("pourriez vous analyser ses resultats ?", True, False),
        ("Analyse ces résultats", True, False),
        ("Pourquoi cette baisse ?", True, False),
        ("Qu'en conclure ?", True, False),
        ("Explique la définition du panier moyen", False, False),
        ("Et pour Menswear ?", False, True),
        ("et le mois dernier ?", False, True),
        ("Quelles catégories rapportent le plus ?", False, False),
    ],
)
def test_followup_detection(question, analysis, elliptic):
    assert is_analysis_request(question) is analysis
    assert is_elliptic_followup(question) is elliptic


def test_store_is_per_session_and_bounded():
    store = ConversationStore(max_sessions=2)
    for sid in ("a", "b", "c"):
        store.put(sid, Turn(sid, "SELECT 1", ["x"], [[1]]))
    assert store.get("a") is None and store.get("c").question == "c"
    assert store.get(None) is None
    old = ConversationStore(max_age_s=0)
    old.put("a", Turn("q", "SELECT 1", [], [], at=0))
    assert old.get("a") is None


# --------------------------------------------------------------------------- #
# Service : comparaison puis « analyse ces résultats »
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_comparison_question_gets_both_periods_and_variation_facts():
    llm = ScriptedLLM(COMPARE_SQL, "Les unités reculent de **34,2 %**.")
    ex = executor((("periode", "units", "ca", "nb_jours"), COMPARE_ROWS))
    events = await run(LLMCopilot(fake_retrieve, llm, ex, calendar=CAL), COMPARE_Q, "s1")
    assert kinds(events) == ["retrieval", "sql", "rows", "token", "done"]
    hint = llm.calls[0][1]["content"]
    assert "P1 = août 2020" in hint and "BETWEEN 20200901 AND 20200922 (22 jours)" in hint
    assert "'P2 septembre 2020'" in hint
    answer_prompt = llm.calls[1][1]["content"]
    assert answer_prompt.index("Faits calculés") < answer_prompt.index("Aperçu du résultat")
    assert "-34,2 % (recul)" in answer_prompt and "par jour" in answer_prompt
    assert STORE.get("s1") is not None and STORE.get("s1").comparison is not None


@pytest.mark.asyncio
async def test_analyse_these_results_drills_down_instead_of_rag():
    service = LLMCopilot(
        fake_retrieve,
        ScriptedLLM(COMPARE_SQL, "Recul de 34,2 %.", DRILL_SQL, "**Constat** ..."),
        executor(
            (("periode", "units", "ca", "nb_jours"), COMPARE_ROWS),
            (("product_group_name", "units_p1", "units_p2"), DRILL_ROWS),
        ),
        calendar=CAL,
    )
    await run(service, COMPARE_Q, "s1")
    events = await run(service, "pourriez vous analyser ses resultats ?", "s1")
    assert kinds(events) == ["retrieval", "sql", "rows", "token", "done"]
    assert events[-1]["followup"] == "analyse" and events[-1]["kind"] == "sql"
    llm = service.llm
    sql_prompt = llm.calls[2][1]["content"]
    assert "Conversation : question précédente" in sql_prompt and "APPROFONDISSEMENT" in sql_prompt
    assert "_p1" in sql_prompt and "BETWEEN 20200801 AND 20200831" in sql_prompt
    analysis_prompt = llm.calls[3]
    assert "ANALYSER" in analysis_prompt[0]["content"]
    assert "Garment Upper body : articles vendus 30 000 -> 18 000" in analysis_prompt[1]["content"]
    assert "Résultat précédent" in analysis_prompt[1]["content"]


@pytest.mark.asyncio
async def test_sessions_do_not_mix():
    service = LLMCopilot(
        fake_retrieve,
        ScriptedLLM(COMPARE_SQL, "Recul.", "Je n'ai pas de résultat."),
        executor((("periode", "units", "ca", "nb_jours"), COMPARE_ROWS)),
        calendar=CAL,
    )
    await run(service, COMPARE_Q, "ranim")
    events = await run(service, "Analyse ces résultats", "lamis")
    assert kinds(events) == ["retrieval", "token", "done"]
    assert "pas de résultat précédent" in events[-1]["answer"]
    assert len(service.llm.calls) == 2  # aucun appel au LLM pour cette réponse


@pytest.mark.asyncio
async def test_analysis_falls_back_to_previous_result_if_drill_down_fails():
    bad = "```sql\nSELECT customer_id FROM dim_customer\n```"
    service = LLMCopilot(
        fake_retrieve,
        ScriptedLLM(COMPARE_SQL, "Recul.", bad, bad, bad, "**Constat** : recul de 34,2 %."),
        executor((("periode", "units", "ca", "nb_jours"), COMPARE_ROWS)),
        calendar=CAL,
    )
    await run(service, COMPARE_Q, "s1")
    events = await run(service, "Analyse ces résultats", "s1")
    assert "error" not in kinds(events)
    sql_event = next(e for e in events if e["type"] == "sql")
    assert "CASE WHEN" in sql_event["sql"]  # la preuve affichée = la requête précédente
    assert "pas de requête d'approfondissement" in service.llm.calls[-1][1]["content"]


@pytest.mark.asyncio
async def test_analysis_of_a_single_period_compares_with_the_previous_one():
    top = (
        "```sql\nSELECT a.product_type_name, round(sum(f.price), 2) AS ca FROM fact_sales f JOIN dim_article a "
        "USING (article_id) WHERE f.date_key BETWEEN 20200901 AND 20200922 GROUP BY 1 ORDER BY 2 DESC LIMIT 10\n```"
    )
    service = LLMCopilot(
        fake_retrieve,
        ScriptedLLM(top, "Trousers en tête.", NO_SQL, DRILL_SQL, "**Constat** ..."),
        executor(
            (("product_type_name", "ca"), (["Trousers", 265.0], ["Sweater", 171.3])),
            (("product_group_name", "units_p1", "units_p2"), DRILL_ROWS),
        ),
        calendar=CAL,
    )
    await run(service, "Quelles catégories rapportent le plus ce mois-ci ?", "s1")
    events = await run(service, "Analyse ces résultats", "s1")
    assert events[-1]["followup"] == "analyse"
    # le LLM avait répondu AUCUNE_REQUETE : relance unique, puis approfondissement
    assert "La base contient bien des ventes" in service.llm.calls[3][-1]["content"]
    assert "P1 = août 2020" in service.llm.calls[2][1]["content"]


@pytest.mark.asyncio
async def test_elliptic_followup_reuses_previous_query():
    other = COMPARE_SQL.replace("20200801 AND 20200831", "20200701 AND 20200731")
    service = LLMCopilot(
        fake_retrieve,
        ScriptedLLM(COMPARE_SQL, "Recul.", other, "Réponse."),
        executor(
            (("periode", "units", "ca", "nb_jours"), COMPARE_ROWS),
            (("periode", "units", "ca", "nb_jours"), COMPARE_ROWS),
        ),
        calendar=CAL,
    )
    await run(service, COMPARE_Q, "s1")
    events = await run(service, "Et pour juillet 2020 par rapport à septembre 2020 ?", "s1")
    prompt = service.llm.calls[2][1]["content"]
    assert "SUITE" in prompt and "P1 = juillet 2020" in prompt
    assert events[-1]["followup"] == "suite"


def test_patch_session_is_idempotent(tmp_path, monkeypatch):
    import patch_session

    (tmp_path / "app" / "routers").mkdir(parents=True)
    (tmp_path / "app" / "schemas.py").write_bytes(
        b'class ChatRequest:\r\n    mode: Literal["auto", "sql", "doc"] = Field(\r\n'
    )
    (tmp_path / "app" / "main.py").write_text("x = service.stream(body.question, body.mode)\n", encoding="utf-8")
    (tmp_path / "app" / "routers" / "chat_v1.py").write_text(
        "y = run.stream(body.prompt, body.mode)\n", encoding="utf-8"
    )
    monkeypatch.setattr(patch_session, "ROOT", tmp_path)
    assert patch_session.main() == 0
    assert patch_session.main() == 0
    schemas = (tmp_path / "app" / "schemas.py").read_bytes()
    assert b"session_id: str | None" in schemas and b"\r\n" in schemas and schemas.count(b"session_id") == 1
    assert "session_id=body.session_id" in (tmp_path / "app" / "main.py").read_text(encoding="utf-8")


class RecordingClient:
    """Faux client « OpenAI » : note le max_tokens de chaque appel ; réponse vide pour la rédaction."""

    def __init__(self, *replies: str) -> None:
        self.max_tokens = 500
        self.replies = list(replies)
        self.seen: list[int] = []

    async def stream(self, messages):
        self.seen.append(self.max_tokens)
        reply = self.replies.pop(0)
        if reply:
            yield reply


@pytest.mark.asyncio
async def test_empty_llm_answer_gets_a_written_fallback_and_more_tokens():
    client = RecordingClient(COMPARE_SQL, "")
    shared = client
    service = LLMCopilot(
        fake_retrieve, client, executor((("periode", "units", "ca", "nb_jours"), COMPARE_ROWS)), calendar=CAL
    )
    events = await run(service, COMPARE_Q, "s1")
    done = events[-1]
    assert done["timings"]["answer_fallback"] == 1.0 and done["timings"]["ttft_ms"] is not None
    assert done["answer"].startswith(
        "**articles vendus : 61 025 (P1 août 2020) -> 40 147 (P2 septembre 2020) : -34,2 %"
    )
    assert "Périmètre" in done["answer"]
    assert shared.max_tokens == 500 and shared.seen == [1024, 2048]  # SQL puis rédaction ; client partagé intact


def test_answer_prompt_asks_for_a_developed_answer():
    from app.services.text_to_sql import ANALYSIS_SYSTEM_PROMPT, ANSWER_SYSTEM_PROMPT

    for part in ("90 à 160 mots", "Lecture :", "Pour aller plus loin :", "Périmètre :", "k€"):
        assert part in ANSWER_SYSTEM_PROMPT
    assert "k€" in ANALYSIS_SYSTEM_PROMPT
