"""Outils d'évaluation (comparaison tolérante, avant/après) et cohérence du golden Text-to-SQL. Hors ligne."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import compare_eval
from eval_text2sql import contains_result, labels_in_order, measures_match, payload, same_result

from app.services.periods import DataCalendar, requested_top_n, resolve_comparison, resolve_period
from app.services.sql_guard import validate_sql

GOLDEN = json.loads((ROOT / "data" / "text2sql_golden.json").read_text(encoding="utf-8"))["items"]


def test_extra_columns_are_accepted_only_in_tolerant_mode():
    ref = [["Trousers", 265.01], ["Sweater", 171.3]]
    gen = [["Trousers", 265.0073, 18.2], ["Sweater", 171.2972, 11.8]]
    assert not same_result(gen, ref)
    assert contains_result(gen, ref)
    assert not contains_result([["Trousers", 265.0], ["Dress", 171.3]], ref)
    assert not contains_result(gen[:1], ref)


def test_labels_in_order():
    assert labels_in_order([["Trousers", 1], [2, "Dress"]]) == ["Trousers", "Dress"]


@pytest.mark.parametrize("item", [i for i in GOLDEN if i["sql"]], ids=lambda i: i["id"])
def test_golden_reference_sql_is_valid(item):
    validate_sql(item["sql"])


@pytest.mark.parametrize("item", [i for i in GOLDEN if "t23" <= i["id"] <= "t28"], ids=lambda i: i["id"])
def test_new_golden_items_match_the_period_resolver(item):
    period = resolve_period(item["question"], DataCalendar.default())
    assert period is not None
    if item["sql"] is None:
        assert period.outside
        return
    assert f"BETWEEN {period.start_key} AND {period.end_key}" in item["sql"]
    if item.get("compare") == "labels":
        assert item["sql"].endswith(f"LIMIT {requested_top_n(item['question'])}")


def test_compare_eval_handles_old_and_new_files(tmp_path, capsys):
    old = {
        "summary": {"execution_accuracy": 0.5},
        "results": [
            {"id": "t01", "question": "q1", "correct": True, "rejections": 0, "error": None},
            {"id": "t02", "question": "q2", "correct": False, "rejections": 2, "error": "sql : illisible"},
        ],
    }
    new = {
        "summary": {"execution_accuracy": 1.0, "execution_accuracy_tolerant": 1.0},
        "results": [
            {"id": "t01", "question": "q1", "correct": True, "correct_tolerant": True, "rejections": 0, "error": None},
            {"id": "t02", "question": "q2", "correct": True, "correct_tolerant": True, "rejections": 0, "error": None},
        ],
    }
    (tmp_path / "a.json").write_text(json.dumps(old), encoding="utf-8")
    (tmp_path / "b.json").write_text(json.dumps(new), encoding="utf-8")
    sys.argv = ["compare_eval.py", str(tmp_path / "a.json"), str(tmp_path / "b.json")]
    assert compare_eval.main() == 0
    out = capsys.readouterr().out
    assert "[strict] 1/2 -> 2/2 ; gagnées : t02" in out
    assert "Questions finies en erreur" in out


def test_golden_comparison_and_followups_are_consistent():
    items = {i["id"]: i for i in GOLDEN}
    p1, p2 = resolve_comparison(items["t29"]["question"], DataCalendar.default())
    assert f"BETWEEN {p1.start_key} AND {p1.end_key}" in items["t29"]["sql"]
    assert f"BETWEEN {p2.start_key} AND {p2.end_key}" in items["t29"]["sql"]
    assert items["t30"]["context"] == [items["t29"]["question"]]
    assert "BETWEEN 20200801 AND 20200831" in items["t31"]["sql"]


def test_measures_match_ignores_labels():
    ref = [["P1 août 2020", 61025, 31], ["P2 septembre 2020", 40147, 22]]
    assert measures_match([["2020-08", 61025, 31, 1630.5], ["2020-09", 40147, 22, 1351.2]], ref)
    assert not measures_match([["2020-08", 50000, 31], ["2020-09", 40147, 22]], ref)


def test_session_id_is_sent_only_for_followups():
    assert payload("q", None) == {"question": "q", "mode": "auto"}
    assert payload("q", "s")["session_id"] == "s"
