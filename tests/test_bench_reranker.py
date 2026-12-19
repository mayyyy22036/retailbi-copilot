"""Tests hors ligne du banc float32 / int8 du reranker (faux reranker, aucun modèle)."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.confidence import auc


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeVariant:
    name = "faux"

    def predict(self, pairs):
        return [0.9 if "bon" in text else 0.1 for _, text in pairs]


def cand(cid, parent, text):
    return SimpleNamespace(chunk_id=cid, parent_id=parent, rerank_text=text)


def test_evaluate_computes_quality_and_latency():
    bench, cal = load("bench_reranker"), load("calibrate_confidence")
    cases = [
        {
            "id": "g09",
            "question": "q",
            "gold": {"g-s06-c01"},
            "cands": [cand("x-s01-c00", "x-s01", "autre"), cand("g-s06-c01", "g-s06", "bon")],
        },
        {"id": "g06", "question": "q", "gold": set(), "cands": [cand("x-s02-c00", "x-s02", "autre")]},
    ]
    out = bench.evaluate(FakeVariant(), cases, 2, cal.is_relevant, auc)
    assert out["hit_at_1"] == 1.0 and out["mrr_at_5"] == 1.0  # hors corpus exclu de Hit@1 / MRR
    assert out["auc"] == 1.0
    assert out["top1"] == {"g09": "g-s06-c01", "g06": "x-s02-c00"}
    assert out["latence_mediane_ms"] >= 0
