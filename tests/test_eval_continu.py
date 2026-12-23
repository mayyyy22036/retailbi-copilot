"""Évaluation continue (US-11) et script de branchement : fonctions pures, aucun LLM, aucune base."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ev = load("eval_continu")
patch = load("patch_analytics")

TEXT2SQL = {
    "summary": {
        "questions": 31,
        "execution_accuracy": 0.839,
        "execution_accuracy_tolerant": 0.903,
        "ttft_ms_median": 1200.0,
    }
}
RAGAS = {
    "judge": "llama",
    "n_ragas": 20,
    "means": {"faithfulness": 0.91, "answer_relevancy": 0.82, "context_recall": None},
}
BACKTEST = {
    "all_levels_beat_naive": True,
    "levels": [
        {"level": "total", "improvement_vs_naive_pct": 7.0},
        {"level": "articles", "improvement_vs_naive_pct": 16.5},
    ],
}
TRENDS = {"cases": 6, "ok": 6}


def test_extract_metrics() -> None:
    m = ev.extract_metrics(TEXT2SQL, RAGAS, BACKTEST, TRENDS)
    assert m["execution_accuracy"] == 0.839 and m["faithfulness"] == 0.91 and m["context_recall"] is None
    assert m["forecast_gain_vs_naive_pct"] == 16.5 and m["trends_checks_ok"] == "6/6"
    empty = ev.extract_metrics(None, None, None, None)
    assert all(v is None for v in empty.values())


def test_check_thresholds_regression_and_forecast() -> None:
    good = ev.extract_metrics(TEXT2SQL, RAGAS, BACKTEST, TRENDS)
    assert ev.check(good, None) == []
    bad = dict(good, execution_accuracy_tolerant=0.70, forecast_beats_naive=False, trends_checks_ok="5/6")
    problems = ev.check(bad, good)
    assert any("execution_accuracy_tolerant = 0.700 < seuil 0.80" in p for p in problems)
    assert any("baisse de 0.903" in p for p in problems)
    strict_only = dict(good, execution_accuracy=0.615)  # colonnes en plus : la stricte seule ne bloque pas
    assert ev.check(strict_only, good) == []
    assert any("base naïve" in p for p in problems) and any("5/6" in p for p in problems)


def test_gate() -> None:
    today = dt.date(2026, 12, 18)
    assert ev.gate([], today)[0] == 0
    fresh = {"date": "2026-12-15T10:00:00", "commit": "abc1234", "problems": []}
    assert ev.gate([fresh], today) == (0, "Évaluation continue OK (mesure du 2026-12-15, commit abc1234).")
    old = dict(fresh, date="2026-11-01T10:00:00")
    assert ev.gate([old], today)[0] == 1
    failing = dict(fresh, problems=["faithfulness = 0.600 < seuil 0.80"])
    assert "faithfulness" in ev.gate([failing], today)[1]


def test_history_and_markdown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ev, "DOCS", tmp_path)
    monkeypatch.setattr(ev, "HISTORY", tmp_path / "eval_history.jsonl")
    monkeypatch.setattr(ev, "REPORT_MD", tmp_path / "EVAL_CONTINUE.md")
    monkeypatch.setattr(ev, "ROOT", tmp_path.parent)
    for name, data in (
        ("eval_text2sql", TEXT2SQL),
        ("eval_ragas", RAGAS),
        ("backtest_prevision", BACKTEST),
        ("check_trends", TRENDS),
    ):
        (tmp_path / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    assert ev.main([]) == 0
    assert ev.main([]) == 0
    entries = ev.read_history(tmp_path / "eval_history.jsonl")
    assert len(entries) == 2 and entries[-1]["execution_accuracy"] == 0.839
    md = (tmp_path / "EVAL_CONTINUE.md").read_text(encoding="utf-8")
    assert "| Exec. acc. |" in md and "0,839" in md and md.count("| OK |") == 2


def test_patch_main_is_idempotent_and_keeps_crlf() -> None:
    original = "app = FastAPI()\r\napp.include_router(x)\r\n"
    once, msg = patch.patch_main(original)
    assert "[OK]" in msg and "app.include_router(analytics_router)" in once and "\r\n" in once
    assert "\n" not in once.replace("\r\n", "")
    twice, msg = patch.patch_main(once)
    assert twice == once and "[déjà fait]" in msg


@pytest.mark.parametrize(
    "flux",
    [
        "translate(run.stream(body.prompt, body.mode), body.top_k, tracked)",
        "translate(run.stream(body.prompt, body.mode, session_id=body.session_id), body.top_k, tracked)",
        "observe(run, tracked, body)",
    ],
)
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_patch_chat_wraps_whatever_stream_expression(flux: str, newline: str) -> None:
    chat = newline.join(
        [
            "from app.services.confidence import calibrate",
            "",
            "        try:",
            f"            async for packet in {flux}:",
            "                yield packet",
            "",
        ]
    )
    once, msg = patch.patch_chat(chat)
    assert "[OK]" in msg
    lines = once.split(newline)
    assert lines[0] == "from app.routers.analytics_v1 import chat_hook as analytics_chat_hook"
    assert lines[4:8] == [
        '            packets = analytics_chat_hook(body.prompt) if body.mode != "doc" else None',
        "            if packets is None:",
        f"                packets = {flux}",
        "            async for packet in packets:",
    ]
    assert lines[8] == "                yield packet"
    if newline == "\n":
        assert "\r" not in once
    else:
        assert "\n" not in once.replace("\r\n", "")
    assert patch.patch_chat(once)[0] == once
    unchanged, msg = patch.patch_chat("autre contenu")
    assert unchanged == "autre contenu" and "[ATTENTION]" in msg


def test_patch_chat_handles_loop_split_by_ruff_format() -> None:
    chat = (
        "from app.services.confidence import calibrate\n\n"
        "        try:\n"
        "            async for packet in translate(\n"
        "                run.stream(body.prompt, body.mode, session_id=body.session_id), body.top_k, tracked\n"
        "            ):\n"
        "                if True:\n"
        "                    yield packet\n"
    )
    once, msg = patch.patch_chat(chat)
    assert "[OK]" in msg
    assert (
        "            if packets is None:\n"
        "                packets = translate(run.stream(body.prompt, body.mode, session_id=body.session_id), "
        "body.top_k, tracked)\n"
        "            async for packet in packets:\n"
        "                if True:\n"
    ) in once
    assert patch.patch_chat(once)[0] == once


def test_stale_reports_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "eval_text2sql.json"
    path.write_text(json.dumps(TEXT2SQL), encoding="utf-8")
    assert ev._load(path) == TEXT2SQL
    assert ev._load(path, since=path.stat().st_mtime + 10) is None  # rapport d'un ancien run : pas recopié
