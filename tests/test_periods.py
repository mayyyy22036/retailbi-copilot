"""Périodes relatives et « top N » : fonctions pures, sans LLM ni base."""

import datetime as dt
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.periods import DataCalendar, requested_top_n, resolve_period

CAL = DataCalendar(dt.date(2018, 9, 20), dt.date(2020, 9, 22))  # mardi 22/09/2020


def span(question):
    period = resolve_period(question, CAL)
    return None if period is None else (period.start_key, period.end_key, period.outside)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Quelles catégories de produits rapportent le plus ce mois-ci ?", (20200901, 20200922, False)),
        ("Top 5 des catégories par chiffre d'affaires sur le dernier mois disponible", (20200901, 20200922, False)),
        ("Quelles catégories ont rapporté le plus en septembre 2020 ?", (20200901, 20200922, False)),
        ("Combien d'articles vendus le mois dernier ?", (20200801, 20200831, False)),
        ("Ventes en Août 2019", (20190801, 20190831, False)),
        ("Combien d'unités cette semaine ?", (20200921, 20200922, False)),
        ("Et la semaine dernière ?", (20200914, 20200920, False)),
        ("CA des 4 dernières semaines", (20200831, 20200922, False)),
        ("unités des trois derniers mois", (20200701, 20200922, False)),
        ("CA des 7 derniers jours", (20200916, 20200922, False)),
        ("Combien de ventes cette année ?", (20200101, 20200922, False)),
        ("Combien de ventes l'année dernière ?", (20190101, 20191231, False)),
        ("Ventes d'aujourd'hui", (20200922, 20200922, False)),
        ("Ventes d'hier", (20200921, 20200921, False)),
        ("Ventes du trimestre dernier", (20200401, 20200630, False)),
        ("Ventes de septembre 2018", (20180920, 20180930, False)),
        ("Quelles sont les ventes d'octobre 2020 ?", (20201001, 20201031, True)),
        ("Combien de ventes en 2021 ?", (20210101, 20211231, True)),
        ("Combien d'articles ont été vendus en 2019 ?", None),
        ("Quelle est la marge brute par couleur ?", None),
        ("Combien d'articles vendus depuis le 2020-07-27 ?", None),
    ],
)
def test_resolve_period(question, expected):
    assert span(question) == expected


def test_partial_month_is_announced():
    period = resolve_period("CA ce mois-ci", CAL)
    assert period is not None
    assert "septembre 2020" in period.label and "partiel" in period.label and "22/09/2020" in period.label
    assert "date_key BETWEEN 20200901 AND 20200922" in period.sql_hint()


def test_calendar_from_date_keys_and_env(monkeypatch):
    assert DataCalendar.from_date_keys(20180920, 20200922) == CAL
    monkeypatch.setenv("DATA_LAST_DATE", "2020-06-30")
    assert DataCalendar.default().last == dt.date(2020, 6, 30)
    monkeypatch.delenv("DATA_LAST_DATE")
    assert DataCalendar.default() == CAL


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Top 5 des catégories par chiffre d'affaires sur le dernier mois disponible", 5),
        ("top10 des couleurs", 10),
        ("Quelles sont les 5 couleurs (colour_group_name) les plus vendues en unités sur toute la période ?", 5),
        ("Quels sont les 10 noms de produits (prod_name) les plus vendus en unités depuis le 2020-07-27 ?", 10),
        ("Les trois meilleures catégories", 3),
        ("Quelles catégories de produits ont rapporté le plus en septembre 2020 ?", 10),
        ("Quel jour de la semaine (day_name) enregistre le plus d'articles vendus ?", 1),
        (
            "Quels sont les 3 groupes d'index (index_group_name) qui ont rapporté le plus sur les 4 dernières semaines ?",
            3,
        ),
        ("Sur les 4 dernières semaines quelles couleurs se vendent le plus ?", 10),
        ("Top 5 des catégories par mois en 2020", None),
        ("Combien d'articles ont été vendus chaque mois de l'année 2019 ?", None),
        ("Quel est l'indice de CA par canal de vente ?", None),
        ("Quelle part des articles vendus l'est le week-end ?", None),
    ],
)
def test_requested_top_n(question, expected):
    assert requested_top_n(question) == expected
