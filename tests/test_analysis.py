"""Moteur d'analyse BI (app/services/analysis.py) et langage naturel (app/services/glossary.py).

Aucun vrai LLM, aucune base : le SQL est écrit par le code puis validé par sql_guard ; la base est un AsyncMock.
Les cas reprennent la conversation de Ranim du 18/12 (couleurs, « d'un mois à l'autre », relances).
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

from fakes_s4 import ScriptedLLM, fake_retrieve

from app.services.analysis import (
    SERIES_MAX_ROWS,
    compute_plan_facts,
    find_filters,
    plan_question,
    preview_rows,
    render_sql,
)
from app.services.conversation import STORE
from app.services.glossary import NaturalStream, column_label, humanize, leaked_terms
from app.services.periods import DataCalendar
from app.services.sql_guard import validate_sql
from app.services.text_to_sql import CopilotService, build_answer_messages

CAL = DataCalendar(dt.date(2018, 9, 20), dt.date(2020, 9, 22))


@pytest.fixture(autouse=True)
def _clear_store():
    STORE.clear()
    yield
    STORE.clear()


def plan(question, previous=None):
    return plan_question(question, CAL, previous)


# --------------------------------------------------------------------------- #
# 1. Lecture de la question : mesure x axe x granularité x période x type
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("question", "kind", "measure", "dimension", "grain"),
    [
        ("Combien d'articles ont été vendus au total dans la base ?", "total", "units", None, None),
        ("Quelles sont les 5 couleurs les plus vendues ?", "ranking", "units", "colour", None),
        ("Top 3 des catégories en chiffre d'affaires en 2019", "ranking", "ca", "product_type", None),
        ("Comment évoluent les ventes d'un jour à l'autre en août 2020 ?", "series", "units", None, "day"),
        ("Ventes par semaine depuis le 2020-07-27", "series", "units", None, "week"),
        ("Chiffre d'affaires mensuel en 2019", "series", "ca", None, "month"),
        ("Évolution trimestrielle du panier moyen", "series", "panier_moyen", None, "quarter"),
        ("Combien de clients différents chaque année ?", "series", "clients", None, "year"),
        ("Comment évoluent les couleurs d'un mois à l'autre ?", "series", "units", "colour", "month"),
        ("Compare les ventes de septembre 2020 et août 2020", "comparison", "units", None, None),
        ("Compare le chiffre d'affaires 2019 vs 2020 par rayon", "comparison", "ca", "index_group", None),
        ("Quels types de produits sont en hausse ?", "growth", "units", "product_type", None),
        ("Quelle part des articles vendus l'est le week-end ?", "share_of", "units", None, None),
        ("Quel jour de la semaine vend le plus ?", "ranking", "units", "weekday", None),
        ("Quel jour a-t-on le plus vendu en 2019 ?", "ranking", "units", "time:day", None),
        ("Répartition des ventes par tranche d'âge", "ranking", "units", "age", None),
        ("Quels sont les 3 produits les moins vendus en 2019 ?", "ranking", "units", "product", None),
    ],
)
def test_question_becomes_a_plan(question, kind, measure, dimension, grain):
    p = plan(question)
    assert p is not None, question
    assert (p.kind, p.measures[0], p.dimension, p.grain) == (kind, measure, dimension, grain)


@pytest.mark.parametrize(
    "question",
    [
        "Quelle est la marge brute par couleur ?",  # non calculable : le LLM explique pourquoi
        "Comment définit-on le panier moyen dans ce projet ?",  # définition : documentation
        "Combien d'articles ont un stock à zéro la dernière semaine ?",  # stock : chemin LLM
        "Bonjour, qui es-tu ?",
        "Ventes de la collection Zebra par mois",  # mot propre inconnu : on ne l'ignore pas en silence
    ],
)
def test_questions_outside_the_planner_go_to_the_llm(question):
    assert plan(question) is None


def test_top_n_and_ascending_order():
    p = plan("Quels sont les 3 produits les moins vendus en 2019 ?")
    assert p.top_n == 3 and p.ascending and p.period.start == dt.date(2019, 1, 1)
    sql, limit = render_sql(p, CAL)
    assert "ASC LIMIT 3" in sql and limit == 3


def test_filters_in_french_and_exact_values():
    labels = {f.dim: f.value for f in find_filters("Ventes de robes noires le week-end pour les 20-29 ans")}
    assert labels == {"weekend": "true", "age": "20-29", "colour": "Black", "product_type": "Dress"}
    assert {f.value for f in find_filters("Combien de Trousers Dark Blue sur le canal 2 ?")} == {
        "2",
        "Trousers",
        "Dark Blue",
    }
    assert find_filters("Top 5 des couleurs") == []  # « Top » n'est pas le type de produit Top


def test_period_range_is_not_a_comparison():
    p = plan("Évolution mensuelle des ventes de janvier à mars 2020")
    assert p.kind == "series" and p.period.start == dt.date(2020, 1, 1) and p.period.end == dt.date(2020, 3, 31)
    whole = plan("Ventes par mois de septembre 2018 à septembre 2020")
    assert whole.kind == "series" and whole.period is None  # toute la période


@pytest.mark.parametrize(
    "question",
    [
        "Combien d'articles ont été vendus au total ?",
        "Quelles sont les 5 couleurs les plus vendues ?",
        "Top 10 des produits depuis le 2020-07-27",
        "Comment évoluent les ventes d'un jour à l'autre ?",
        "Comment évoluent les parts des 5 couleurs principales d'une année à l'autre ?",
        "Chiffre d'affaires par semaine des robes noires en 2020",
        "Évolution trimestrielle du panier moyen",
        "Articles par panier par mois en 2019",
        "Prix moyen par rayon",
        "Combien de clients compte chaque statut de club ?",
        "Compare les ventes en unités et en chiffre d'affaires entre septembre 2020 et août 2020",
        "Compare 2019 vs 2020 par catégorie",
        "Quelles couleurs reculent ce mois-ci ?",
        "Quelle part du chiffre d'affaires passe par le canal 2 en 2019 ?",
        "Quel mois a le plus vendu ?",
        "Ventes par jour de la semaine",
        "Ventes par saison",
        "Combien de références différentes vendues au T2 2020 ?",
        "Chiffre d'affaires du 15 mars 2020",
    ],
)
def test_every_plan_renders_a_valid_sql(question):
    p = plan(question)
    assert p is not None, question
    sql, limit = render_sql(p, CAL)
    validated = validate_sql(sql, limit)
    assert validated.limit <= max(limit, 1) or validated.limit_added
    assert "CURRENT_DATE" not in validated.sql.upper()


def test_long_daily_series_by_segment_is_capped_and_coarsened_if_needed():
    p = plan("Comment évoluent les 5 couleurs principales d'un jour à l'autre ?")
    sql, limit = render_sql(p, CAL)
    assert p.grain == "day" and limit == SERIES_MAX_ROWS  # 734 jours x 5 couleurs = 3 670 lignes : ça passe
    wide = plan("Comment évoluent les 20 couleurs principales et leurs parts d'un jour à l'autre ?")
    assert wide.grain == "week" and "présentée par semaine" in wide.notes[0]


# --------------------------------------------------------------------------- #
# 2. Relances : même mesure, même axe, même période
# --------------------------------------------------------------------------- #
def test_ranim_conversation_keeps_the_measure_and_the_axis():
    first = plan("Quelles sont les 5 couleurs (colour_group_name) les plus vendues en unités sur toute la période ?")
    second = plan("comment évoluent ces parts de couleur d'une année à l'autre ?", first)
    assert (second.kind, second.measures, second.dimension, second.grain) == ("series", ("units",), "colour", "year")
    assert second.with_share and second.top_n == 5  # les mêmes 5 couleurs, leurs parts
    third = plan("alors d'un mois a lautre", second)  # sans apostrophe, comme tapé
    assert (third.kind, third.measures, third.dimension, third.grain) == ("series", ("units",), "colour", "month")
    statement = plan("les donnees sont de septembre 2018 a septembre 2020", third)
    assert statement.kind == "series" and statement.comparison is None and statement.period is None
    daily = plan("et d'un jour à l'autre ?", statement)
    assert daily.grain == "day" and daily.measures == ("units",)
    in_value = plan("et en chiffre d'affaires ?", daily)
    assert in_value.measures == ("ca",) and in_value.grain == "day" and in_value.dimension == "colour"
    dresses = plan("et pour les robes ?", in_value)
    assert [f.value for f in dresses.filters] == ["Dress"] and dresses.measures == ("ca",)


def test_followup_period_change_keeps_the_ranking():
    first = plan("Quelles catégories de produits rapportent le plus ce mois-ci ?")
    nxt = plan("Et le mois dernier ?", first)
    assert nxt.kind == "ranking" and nxt.measures == ("ca",) and nxt.dimension == "product_type"
    assert (nxt.period.start, nxt.period.end) == (dt.date(2020, 8, 1), dt.date(2020, 8, 31))


# --------------------------------------------------------------------------- #
# 3. Faits calculés : toutes les lignes, pas de « devance de 0 % »
# --------------------------------------------------------------------------- #
def test_series_facts_cover_the_whole_series_not_only_the_first_rows():
    p = plan("Combien d'articles vendus par mois ?")
    months = [f"{y}-{m:02d}" for y in (2018, 2019, 2020) for m in range(1, 13)]
    months = [x for x in months if "2018-09" <= x <= "2020-09"]
    rows = [[mth, 1000 + 10 * i] for i, mth in enumerate(months)]
    facts = " ".join(compute_plan_facts(p, ["mois", "units"], rows, CAL))
    assert "25 mois, de 2018-09 à 2020-09" in facts
    assert "2018-09, 2020-09" in facts  # mois incomplets signalés et exclus
    assert "De 2018-10 à 2020-08" in facts
    shown, note = preview_rows(p, ["mois", "units"], rows, 10)
    assert shown[0][0] == "2018-09" and shown[-1][0] == "2020-09" and "25 lignes" in note


def test_close_ranking_never_says_zero_percent():
    p = plan("Quelles couleurs rapportent le plus ?")
    facts = " ".join(
        compute_plan_facts(
            p, ["colour_group_name", "ca", "part_ca_pct"], [["Black", 2654.0, 41.2], ["Dark Blue", 2650.0, 41.1]], CAL
        )
    )
    assert "0 %" not in facts.replace("41", "") and "quasiment à égalité" in facts


def test_share_by_segment_over_time_in_points():
    first = plan("Quelles sont les 2 couleurs les plus vendues ?")
    p = plan("comment évoluent ces parts d'une année à l'autre ?", first)
    rows = [
        [2018, "Black", 300, 30.0],
        [2018, "White", 100, 10.0],
        [2018, "Autres", 600, 60.0],
        [2019, "Black", 3200, 32.0],
        [2019, "White", 900, 9.0],
        [2019, "Autres", 5900, 59.0],
        [2020, "Black", 2500, 34.0],
        [2020, "White", 600, 8.0],
        [2020, "Autres", 4300, 58.0],
    ]
    facts = " ".join(compute_plan_facts(p, ["annee", "colour_group_name", "units", "part_units_pct"], rows, CAL))
    assert "Black 30,0 % → 34,0 % (+4,0 pt)" in facts and "Black est en tête sur 3 années sur 3" in facts


# --------------------------------------------------------------------------- #
# 4. Langage naturel
# --------------------------------------------------------------------------- #
def test_column_labels_are_business_words():
    assert column_label("colour_group_name") == "Couleur"
    assert column_label("units") == "Articles vendus"
    assert column_label("part_ca_pct") == "Part du chiffre d'affaires (%)"
    assert column_label("units_p2") == "Articles vendus (P2)"
    assert column_label("part_weekend_pct") == "Part weekend (%)"
    assert column_label("Black") == "Black"


def test_humanize_removes_database_words_and_html_entities():
    raw = (
        "On joint fact_sales à dim_date via date_key et on somme la colonne price (indice de CA). "
        "Black : 544 000 units, part_units_pct 34,7. L&#39;essentiel : le CA de colour_group_name."
    )
    text = humanize(raw)
    assert leaked_terms(text) == []
    assert "l'essentiel" in text.lower() and "chiffre d'affaires" in text and "articles vendus" in text


def test_natural_stream_gives_the_same_text_token_by_token():
    raw = "Le **CA** de colour_group_name Black progresse ; units en hausse, l&#39;écart se creuse. " * 3
    stream = NaturalStream()
    out = "".join(stream.feed(raw[i : i + 4]) for i in range(0, len(raw), 4)) + stream.flush()
    assert out == humanize(raw) and leaked_terms(out) == []


def test_answer_prompt_has_no_column_name_and_no_sql():
    p = plan("Quelles sont les 5 couleurs les plus vendues ?")
    rows = [["Black", 544000, 34.7], ["White", 166854, 10.6], ["Dark Blue", 107812, 6.9]]
    columns = ["colour_group_name", "units", "part_units_pct"]
    facts = compute_plan_facts(p, columns, rows, CAL)
    messages = build_answer_messages(
        "Top 5 couleurs ?", "SELECT ...", columns, rows, 3, facts=facts, calendar=CAL, plan=p, period="x"
    )
    user = messages[1]["content"]
    assert leaked_terms(user) == [] and "SELECT" not in user
    assert '"Couleur": "Black"' in user and '"Articles vendus": "544 000"' in user
    assert "jamais « CA »" in messages[0]["content"]


# --------------------------------------------------------------------------- #
# 5. Service complet (LLM simulé, base simulée)
# --------------------------------------------------------------------------- #
def db(*results):
    ex = AsyncMock()
    ex.run.side_effect = [(list(c), [list(r) for r in rows]) for c, rows in results]
    return ex


async def ask(service, question, session="s1"):
    return [e async for e in service.stream(question, "auto", session_id=session)]


@pytest.mark.asyncio
async def test_planner_answers_without_asking_the_llm_for_sql():
    llm = ScriptedLLM("**Black arrive en tête.** Le CA de colour_group_name Black : 544 000 units.")
    ex = db((("colour_group_name", "units", "part_units_pct"), [["Black", 544000, 34.7], ["White", 166854, 10.6]]))
    events = await ask(
        CopilotService(fake_retrieve, llm, ex, calendar=CAL), "Quelles sont les 5 couleurs les plus vendues ?"
    )
    assert len(llm.calls) == 1  # une seule rédaction : aucun appel LLM pour écrire le SQL (TTFT plus court)
    sql = next(e for e in events if e["type"] == "sql")
    assert "LIMIT 5" in sql["sql"] and sql["analysis"].startswith("articles vendus par couleur")
    rows = next(e for e in events if e["type"] == "rows")
    assert rows["labels"]["colour_group_name"] == "Couleur" and rows["truncated"] is False
    done = events[-1]
    assert done["engine"] == "planner" and leaked_terms(done["answer"]) == []
    assert "".join(e["text"] for e in events if e["type"] == "token") == done["answer"]


@pytest.mark.asyncio
async def test_followups_in_the_same_conversation_keep_units():
    llm = ScriptedLLM("Réponse 1.", "Réponse 2.", "Réponse 3.")
    ex = db(
        (("colour_group_name", "units", "part_units_pct"), [["Black", 544000, 34.7], ["White", 166854, 10.6]]),
        (
            ("annee", "colour_group_name", "units", "part_units_pct"),
            [[2018, "Black", 10, 40.0], [2020, "Black", 12, 41.0]],
        ),
        (
            ("mois", "colour_group_name", "units", "part_units_pct"),
            [["2018-09", "Black", 10, 40.0], ["2020-09", "Black", 12, 41.0]],
        ),
    )
    service = CopilotService(fake_retrieve, llm, ex, calendar=CAL)
    await ask(service, "Quelles sont les 5 couleurs les plus vendues en unités sur toute la période ?")
    second = await ask(service, "comment évoluent ces parts de couleur d'une année à l'autre ?")
    third = await ask(service, "alors d'un mois a lautre")
    sqls = [c.args[0] for c in ex.run.call_args_list]
    assert all("price" not in s.lower() for s in sqls)  # jamais de passage silencieux au chiffre d'affaires
    assert "d.year AS annee" in sqls[1] and "MAKE_DATE" in sqls[2].upper()
    assert third[-1]["kind"] == "sql" and third[-1]["engine"] == "planner"  # plus de réponse documentaire
    assert "LIMIT 5" in sqls[1]  # les 5 mêmes couleurs
    assert second[-1]["engine"] == "planner"


@pytest.mark.asyncio
async def test_truncated_result_is_flagged():
    llm = ScriptedLLM("ok")
    p = plan("Comment évoluent les 5 couleurs principales d'un jour à l'autre ?")
    _, limit = render_sql(p, CAL)
    rows = [[f"2019-01-{1 + i % 28:02d}", "Black", 1] for i in range(limit)]
    ex = db((("jour", "colour_group_name", "units"), rows))
    events = await ask(
        CopilotService(fake_retrieve, llm, ex, calendar=CAL),
        "Comment évoluent les 5 couleurs principales d'un jour à l'autre ?",
    )
    assert next(e for e in events if e["type"] == "rows")["truncated"] is True
    assert "tronqué" in llm.calls[0][1]["content"]


@pytest.mark.asyncio
async def test_analyse_after_a_planner_answer_drills_down_without_llm_sql():
    llm = ScriptedLLM("Réponse.", "**Constat** : recul.")
    ex = db(
        (("periode", "units", "nb_jours"), [["P1 août 2020", 61025, 31], ["P2 septembre 2020", 40147, 22]]),
        (
            ("product_group_name", "units_p1", "units_p2", "evolution_pct"),
            [["Garment Upper body", 30000, 18000, -40.0]],
        ),
    )
    service = CopilotService(fake_retrieve, llm, ex, calendar=CAL)
    await ask(service, "Compare les ventes entre septembre 2020 et août 2020")
    events = await ask(service, "Analyse ces résultats")
    drill = ex.run.call_args_list[1].args[0]
    assert "20200801 AND 20200831" in drill and "20200901 AND 20200922" in drill and "product_group_name" in drill
    assert len(llm.calls) == 2 and "ANALYSER" in llm.calls[1][0]["content"]
    assert events[-1]["followup"] == "analyse" and events[-1]["engine"] == "planner"


@pytest.mark.asyncio
async def test_html_entities_never_reach_the_user():
    llm = ScriptedLLM("L&#39;essentiel : Black domine. ")
    ex = db((("colour_group_name", "units", "part_units_pct"), [["Black", 5, 50.0], ["White", 5, 50.0]]))
    events = await ask(CopilotService(fake_retrieve, llm, ex, calendar=CAL), "Top 2 couleurs")
    assert events[-1]["answer"].startswith("L'essentiel")


# --------------------------------------------------------------------------- #
# 6. Évaluation : séries comparées valeur par valeur, jargon compté
# --------------------------------------------------------------------------- #
def test_series_are_compared_whatever_the_month_label():
    sys.path.insert(0, str(ROOT / "scripts"))
    from eval_text2sql import series_match

    reference = [[1, 100], [2, 120]]  # d.month, units
    assert series_match([["2019-01", 100, None], ["2019-02", 120, 20.0]], reference, ["month", "units"])
    assert not series_match([["2019-01", 100], ["2019-02", 121]], reference, ["month", "units"])
