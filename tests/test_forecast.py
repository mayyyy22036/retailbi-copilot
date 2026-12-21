"""Prévision (US-21) : Holt-Winters vectorisé, bases naïves, backtest. Données simulées, aucune base."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.analytics.forecast import (
    backtest,
    forecast_model,
    holt_winters,
    moving_average,
    naive_last_week,
    series_mae,
    winsorize,
)


def seasonal_series(n_series: int = 40, n_days: int = 140, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(n_days)
    level = rng.uniform(2, 20, n_series)[:, None]
    weekly = 1 + 0.35 * np.sin(2 * np.pi * t / 7)
    drift = 1 + 0.003 * t
    return rng.poisson(level * weekly[None, :] * drift[None, :]).astype(float)


def test_model_beats_naive_on_seasonal_noisy_series() -> None:
    report = backtest(seasonal_series(), horizon=7, folds=4, level="simulé")
    assert report.beats_naive
    assert report.mae["modele"] < report.mae["naive_semaine_precedente"]
    assert report.wins_vs_naive_pct > 70
    assert report.improvement_vs_naive_pct > 0


def test_perfect_weekly_pattern_is_learned() -> None:
    pattern = np.tile([10, 12, 14, 16, 20, 30, 8], 12).astype(float)
    result = holt_winters(pattern, horizon=7)
    assert result.forecast.shape == (1, 7)
    np.testing.assert_allclose(result.forecast[0], pattern[:7], atol=0.5)


def test_vectorized_fit_equals_fitting_each_series_alone() -> None:
    data = seasonal_series(n_series=5)
    together = holt_winters(data, horizon=7)
    for i in range(5):
        alone = holt_winters(data[i], horizon=7)
        np.testing.assert_allclose(together.forecast[i], alone.forecast[0])
        assert together.params[i] == alone.params[0]


def test_forecast_is_never_negative_and_deterministic() -> None:
    falling = np.maximum(np.linspace(30, 0, 60) + np.tile([0, 0, 0, 0, 0, 3, 0], 9)[:60], 0)
    a, b = holt_winters(falling, 14), holt_winters(falling, 14)
    assert (a.forecast >= 0).all()
    np.testing.assert_array_equal(a.forecast, b.forecast)


def test_short_history_falls_back_to_recent_mean() -> None:
    result = holt_winters([1, 2, 3, 4, 5], horizon=3)
    np.testing.assert_allclose(result.forecast[0], [3, 3, 3])


def test_baselines() -> None:
    y = np.arange(1, 29, dtype=float)
    np.testing.assert_array_equal(naive_last_week(y, 9)[0], [22, 23, 24, 25, 26, 27, 28, 22, 23])
    np.testing.assert_allclose(moving_average(y, 2)[0], [14.5, 14.5])


def test_backtest_needs_enough_history() -> None:
    with pytest.raises(ValueError, match="trop court"):
        backtest(np.ones((1, 30)), horizon=7, folds=4)
    assert series_mae(np.ones(20)) is None
    assert series_mae(seasonal_series(1)[0]) is not None


def test_invalid_horizon() -> None:
    with pytest.raises(ValueError):
        holt_winters(np.ones(30), horizon=0)


def test_winsorize_caps_isolated_spikes_only() -> None:
    y = np.tile([100.0, 110, 120, 105, 130, 150, 90], 6)
    spiky = y.copy()
    spiky[30] = 1000.0
    capped = winsorize(spiky)[0]
    assert capped[30] < 250 and np.array_equal(np.delete(capped, 30), np.delete(y, 30))
    counts = np.array([0, 1, 0, 2, 0, 0, 3, 1, 0, 0, 2, 0, 1, 0] * 3, dtype=float)
    np.testing.assert_array_equal(winsorize(counts)[0], counts)  # petits volumes : rien n'est écrêté


def test_model_beats_naive_when_history_has_promotion_spikes() -> None:
    rng = np.random.default_rng(7)
    t = np.arange(182)
    base = 2500 * (1 + 0.12 * np.sin(2 * np.pi * t / 7)) * (1 + 0.15 * np.sin(2 * np.pi * t / 60))
    spikes = np.where(rng.random((20, 182)) < 0.06, rng.uniform(1.5, 3, (20, 182)), 1.0)
    report = backtest(rng.poisson(base * spikes).astype(float), horizon=7, folds=4)
    assert report.beats_naive and report.wins_vs_naive_pct >= 70
    assert forecast_model(np.ones(60), 7).forecast.shape == (1, 7)
