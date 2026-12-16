"""Calibration du score Cross-Encoder pour la jauge de confiance du frontend (séance 5).

Problème mesuré : bge-reranker-base (entraîné surtout en anglais et en chinois) donne des scores absolus très bas
sur notre corpus français, même pour le bon extrait (« Marge brute — non calculable » : 6 %). Le CLASSEMENT reste
bon (le bon extrait est 1er), mais le score brut n'est pas une probabilité utilisable avec les seuils 0,85 / 0,70.

Solution : calibration de Platt apprise sur le golden dataset (scripts/calibrate_confidence.py) :
    confiance = sigmoïde(a * logit(score_brut) + b)
La fonction est croissante : elle ne change jamais l'ordre des extraits, seulement l'échelle affichée.
Sans fichier de calibration, le score brut est affiché tel quel (et signalé comme non calibré).
"""

from __future__ import annotations

import json
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "data" / "confidence_calibration.json"
EPS = 1e-6
MAX_SLOPE = 50.0


def logit(p: float) -> float:
    p = min(max(p, EPS), 1 - EPS)
    return math.log(p / (1 - p))


def sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    z = math.exp(x)
    return z / (1.0 + z)


def to_probability(score: float) -> float:
    """Score brut du reranker -> [0, 1] (sentence-transformers applique déjà une sigmoïde à bge-reranker-base)."""
    return score if 0.0 <= score <= 1.0 else sigmoid(score)


@lru_cache(maxsize=1)
def load_calibration(path: str | None = None) -> dict[str, Any] | None:
    file = Path(path or os.getenv("CONFIDENCE_CALIBRATION", str(DEFAULT_PATH)))
    if not file.exists():
        return None
    data = json.loads(file.read_text(encoding="utf-8"))
    if data.get("method") != "platt" or not {"a", "b"} <= data.keys():
        return None
    if not (0 < float(data["a"]) <= MAX_SLOPE and abs(float(data["b"])) <= MAX_SLOPE):
        return None  # calibration aberrante (ex. ancienne version divergente) : on affiche le score brut
    return data


def calibrate(score: float, calibration: dict[str, Any] | None) -> float:
    p = to_probability(score)
    if not calibration:
        return p
    return sigmoid(float(calibration["a"]) * logit(p) + float(calibration["b"]))


# --------------------------------------------------------------------------- #
# Apprentissage (utilisé par scripts/calibrate_confidence.py, testé hors ligne)
# --------------------------------------------------------------------------- #
def _platt_loss(a: float, b: float, xs: list[float], ts: list[float], l2: float) -> float:
    loss = 0.0
    for x, t in zip(xs, ts):
        z = a * x + b
        # log(1 + e^z) - t*z, écrit de façon stable
        loss += (z if z > 0 else 0.0) + math.log1p(math.exp(-abs(z))) - t * z
    return loss + 0.5 * l2 * (a * a + b * b)


def fit_platt(scores: list[float], labels: list[int], iterations: int = 200, l2: float = 1e-3) -> tuple[float, float]:
    """Régression logistique à 1 variable (x = logit du score brut), cibles lissées de Platt.

    Newton protégé (Lin, Lin & Weng 2007) : départ a = 0, b = log-cote a priori, recherche linéaire par
    demi-pas tant que la perte n'a pas baissé, petite pénalité L2. Sans ces protections, Newton diverge
    quand tous les scores sont très bas (cas réel du 16/12 : a ≈ 2e10, fonction en marche d'escalier).
    """
    if len(scores) != len(labels) or not scores:
        raise ValueError("scores et labels doivent avoir la même longueur non nulle")
    n_pos = sum(labels)
    n_neg = len(labels) - n_pos
    if n_pos == 0 or n_neg == 0:
        raise ValueError("il faut au moins un exemple pertinent et un non pertinent")
    hi, lo = (n_pos + 1) / (n_pos + 2), 1 / (n_neg + 2)
    xs = [logit(to_probability(s)) for s in scores]
    ts = [hi if y else lo for y in labels]
    a, b = 0.0, math.log((n_pos + 1) / (n_neg + 1))
    loss = _platt_loss(a, b, xs, ts, l2)
    for _ in range(iterations):
        g_a = l2 * a
        g_b = l2 * b
        h_aa = h_bb = l2
        h_ab = 0.0
        for x, t in zip(xs, ts):
            p = sigmoid(a * x + b)
            w = p * (1 - p)
            g_a += (p - t) * x
            g_b += p - t
            h_aa += w * x * x
            h_ab += w * x
            h_bb += w
        if abs(g_a) < 1e-7 and abs(g_b) < 1e-7:
            break
        det = h_aa * h_bb - h_ab * h_ab
        da = (h_bb * g_a - h_ab * g_b) / det
        db = (h_aa * g_b - h_ab * g_a) / det
        step = 1.0
        while step > 1e-10:
            na, nb = a - step * da, b - step * db
            new_loss = _platt_loss(na, nb, xs, ts, l2)
            if new_loss < loss + 1e-4 * step * (g_a * -da + g_b * -db):
                break
            step /= 2
        else:
            break  # plus aucune amélioration possible
        a, b, loss = na, nb, new_loss
    return a, b


def auc(scores: list[float], labels: list[int]) -> float:
    """Probabilité qu'un extrait pertinent ait un score plus haut qu'un non pertinent (Mann-Whitney)."""
    pos = [s for s, y in zip(scores, labels) if y]
    neg = [s for s, y in zip(scores, labels) if not y]
    if not pos or not neg:
        return float("nan")
    wins = sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in pos for n in neg)
    return wins / (len(pos) * len(neg))
