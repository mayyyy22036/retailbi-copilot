"""Tests de la calibration de confiance (séance 5) : purs calculs, faux moteur, aucun modèle."""

import importlib.util
import json
import math
import random
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.routers import chat_v1
from app.services import confidence as conf


def load_script():
    spec = importlib.util.spec_from_file_location("calibrate_confidence", ROOT / "scripts" / "calibrate_confidence.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def synthetic(seed: int = 0):
    """Reranker « français » : pertinents vers 5-30 %, non pertinents vers 0,1-1 % (bien classés, mal calibrés)."""
    rng = random.Random(seed)
    pos = [conf.sigmoid(rng.gauss(-1.8, 0.8)) for _ in range(25)]
    neg = [conf.sigmoid(rng.gauss(-6.0, 1.2)) for _ in range(150)]
    return pos + neg, [1] * len(pos) + [0] * len(neg)


def test_logit_sigmoid_roundtrip_and_clipping():
    assert conf.sigmoid(conf.logit(0.3)) == pytest.approx(0.3)
    assert conf.logit(0.0) == pytest.approx(conf.logit(conf.EPS))
    assert 0.0 < conf.sigmoid(-800) < 1e-300 or conf.sigmoid(-800) == 0.0
    assert conf.sigmoid(800) == 1.0


def test_fit_platt_lifts_well_ranked_but_low_scores():
    scores, labels = synthetic()
    a, b = conf.fit_platt(scores, labels)
    cal = {"method": "platt", "a": a, "b": b}
    pos = sorted(conf.calibrate(s, cal) for s, y in zip(scores, labels) if y)
    neg = sorted(conf.calibrate(s, cal) for s, y in zip(scores, labels) if not y)
    assert a > 0  # fonction croissante : l'ordre est conservé
    assert pos[len(pos) // 2] > 0.7  # un bon extrait typique passe au-dessus de 0,70
    assert neg[len(neg) // 2] < 0.05  # un mauvais extrait typique reste très bas


def test_calibration_keeps_order():
    cal = {"method": "platt", "a": 0.8, "b": 3.0}
    raw = [0.0001, 0.001, 0.01, 0.06, 0.3, 0.67, 0.99]
    out = [conf.calibrate(r, cal) for r in raw]
    assert out == sorted(out)


def test_fit_platt_rejects_single_class():
    with pytest.raises(ValueError):
        conf.fit_platt([0.1, 0.2], [1, 1])
    with pytest.raises(ValueError):
        conf.fit_platt([], [])


def test_auc():
    assert conf.auc([0.9, 0.8, 0.1, 0.2], [1, 1, 0, 0]) == 1.0
    assert conf.auc([0.1, 0.9], [1, 0]) == 0.0
    assert conf.auc([0.5, 0.5], [1, 0]) == 0.5


def test_load_calibration_reads_file(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    path.write_text(json.dumps({"method": "platt", "a": 1.0, "b": 2.0}), encoding="utf-8")
    conf.load_calibration.cache_clear()
    monkeypatch.setenv("CONFIDENCE_CALIBRATION", str(path))
    assert conf.load_calibration() == {"method": "platt", "a": 1.0, "b": 2.0}
    conf.load_calibration.cache_clear()
    monkeypatch.setenv("CONFIDENCE_CALIBRATION", str(tmp_path / "absent.json"))
    assert conf.load_calibration() is None
    conf.load_calibration.cache_clear()


def test_citations_use_calibration_when_present(monkeypatch):
    chunks = [
        {
            "chunk_id": "g-s18-c01",
            "doc_id": "glossaire_kpi",
            "section": "Marge brute — non calculable",
            "parent_id": "g-s18",
            "content": "La marge brute ne peut pas être calculée.",
            "scores": {"cross": 0.06},
        }
    ]
    monkeypatch.setattr(chat_v1, "load_calibration", lambda: {"method": "platt", "a": 1.0, "b": 4.0})
    cit = chat_v1.build_citations(
        chunks, ["## Marge brute — non calculable\n\nLa marge brute ne peut pas être calculée."]
    )
    assert cit[0]["metadata"]["score_kind"] == "cross-encoder-calibre"
    assert cit[0]["metadata"]["raw_scores"]["cross"] == 0.06  # le score brut reste visible
    assert cit[0]["score"] == pytest.approx(conf.sigmoid(conf.logit(0.06) + 4.0), abs=1e-4)
    monkeypatch.setattr(chat_v1, "load_calibration", lambda: None)
    cit = chat_v1.build_citations(chunks, ["## Marge brute — non calculable\n\nx"])
    assert cit[0]["score"] == 0.06 and cit[0]["metadata"]["score_kind"] == "cross-encoder"


def test_collect_pairs_labels_by_parent_section():
    script = load_script()
    assert script.parent_of("glossaire_kpi-s06-c01") == "glossaire_kpi-s06"
    assert script.parent_of("dictionnaire_donnees-s04-row09") == "dictionnaire_donnees-s04"

    def cand(cid, parent):
        return SimpleNamespace(chunk_id=cid, parent_id=parent, rerank_text=cid)

    fused = [cand("glossaire_kpi-s06-c00", "glossaire_kpi-s06"), cand("regles_metier-s02-c01", "regles_metier-s02")]
    engine = SimpleNamespace(
        retrieve=lambda q: SimpleNamespace(fused=fused),
        reranker=SimpleNamespace(predict=lambda pairs: [0.2 if "glossaire" in p[1] else 0.01 for p in pairs]),
    )
    items = [
        {"id": "g09", "type": "factuel", "question": "panier ?", "ground_truth_contexts": ["glossaire_kpi-s06-c01"]},
        {"id": "g06", "type": "hors_corpus", "question": "magasins ?", "ground_truth_contexts": []},
    ]
    scores, labels, per_q = script.collect_pairs(engine, items)
    assert scores == [0.2, 0.01, 0.2, 0.01]
    assert labels == [1, 0, 0, 0]  # c00 compte : même section parente que la référence c01
    assert per_q[0]["top1_pertinent"] is True and per_q[1]["top1_pertinent"] is False


def test_row_chunks_need_exact_match():
    script = load_script()
    gold = {"dictionnaire_donnees-s04-row09", "glossaire_kpi-s06-c01"}
    assert script.is_relevant("dictionnaire_donnees-s04-row09", "dictionnaire_donnees-s04", gold)
    assert not script.is_relevant("dictionnaire_donnees-s04-row14", "dictionnaire_donnees-s04", gold)
    assert not script.is_relevant("dictionnaire_donnees-s04-c00", "dictionnaire_donnees-s04", gold)
    assert script.is_relevant("glossaire_kpi-s06-c00", "glossaire_kpi-s06", gold)
    assert not script.is_relevant("glossaire_kpi-s07-c00", "glossaire_kpi-s07", gold)


def test_fit_platt_does_not_diverge_on_very_low_overlapping_scores():
    """Cas réel du 16/12 : médianes brutes 0,029 (pertinent) / 0,0005 (non), AUC ~0,79, 48 / 102 paires.
    L'ancienne version renvoyait a ~ 2e10 (marche d'escalier 0 % / 100 %)."""
    rng = random.Random(7)
    pos = [conf.sigmoid(rng.gauss(conf.logit(0.029), 2.6)) for _ in range(48)]
    neg = [conf.sigmoid(rng.gauss(conf.logit(0.0005), 2.6)) for _ in range(102)]
    scores, labels = pos + neg, [1] * 48 + [0] * 102
    a, b = conf.fit_platt(scores, labels)
    assert 0 < a < 5 and abs(b) < 20
    cal = {"method": "platt", "a": a, "b": b}
    out = [conf.calibrate(s, cal) for s in sorted(scores)]
    assert out == sorted(out)
    assert len({round(v, 2) for v in out}) > 20  # une vraie échelle, pas deux marches
    mean_pos = sum(conf.calibrate(s, cal) for s in pos) / len(pos)
    assert 0.3 < mean_pos < 0.9


def test_fit_platt_separable_data_stays_finite():
    scores = [0.9, 0.8, 0.7, 0.01, 0.001, 0.0001]
    a, b = conf.fit_platt(scores, [1, 1, 1, 0, 0, 0])
    assert math.isfinite(a) and math.isfinite(b) and a < 100


def test_load_calibration_ignores_diverged_file(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    path.write_text(json.dumps({"method": "platt", "a": 21699361834.9, "b": 70460762374.6}), encoding="utf-8")
    conf.load_calibration.cache_clear()
    monkeypatch.setenv("CONFIDENCE_CALIBRATION", str(path))
    assert conf.load_calibration() is None
    conf.load_calibration.cache_clear()
