"""Prévision légère des ventes (US-21) : lissage exponentiel saisonnier de Holt-Winters, additif, tendance amortie.

Pourquoi ce modèle :
  - les ventes de mode ont un cycle hebdomadaire marqué (jour de la semaine) et un niveau qui dérive lentement ;
  - Holt-Winters capte les deux avec 4 paramètres, sans GPU ni dépendance lourde (numpy seulement) ;
  - il s'ajuste en quelques millisecondes pour des centaines de séries à la fois (calcul vectorisé ci-dessous).

Les paramètres (alpha, beta, gamma, phi) sont choisis PAR SÉRIE dans une petite grille, en minimisant l'erreur de
prévision à un pas sur la partie d'apprentissage uniquement (jamais sur la période testée).

Le modèle retenu (forecast_model) ne force pas Holt-Winters partout : pour chaque série, il compare sur ses
6 dernières semaines connues Holt-Winters, la moyenne 28 jours et la moyenne 28 jours avec profil de la semaine,
puis garde la meilleure. Une série très bruitée sans cycle net (le total, par exemple) est mieux prévue par une
moyenne ; une série à cycle hebdomadaire marqué l'est par Holt-Winters. Le choix n'utilise que le passé.

Bases de comparaison (le critère d'acceptation exige de battre la base naïve) :
  - naïve « semaine précédente » : les 7 prochains jours = les 7 derniers jours observés ;
  - moyenne mobile 28 jours : chaque jour prévu = moyenne des 28 derniers jours.

Backtest : origine glissante. Pour chaque pli, on masque les `horizon` derniers jours, on prévoit à partir du passé
seul, puis on compare avec les ventes réelles masquées (MAE = erreur absolue moyenne, en unités par jour).
"""

from __future__ import annotations

import itertools
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]

SEASON = 7
DEFAULT_GRID: tuple[tuple[float, float, float, float], ...] = tuple(
    itertools.product(
        (0.05, 0.1, 0.2, 0.35, 0.5),  # alpha : vitesse d'adaptation du niveau
        (0.0, 0.05),  # beta : vitesse d'adaptation de la tendance (0 = pas de tendance)
        (0.0, 0.1, 0.25),  # gamma : vitesse d'adaptation du profil hebdomadaire
        (0.9,),  # phi : amortissement de la tendance (évite d'extrapoler une pente à l'infini)
    )
)
METHOD_LABEL = (
    "pour chaque série, la méthode qui a le mieux prévu ses 6 semaines précédentes parmi : lissage exponentiel "
    "saisonnier (Holt-Winters additif, cycle de 7 jours, tendance amortie, pics isolés écrêtés), moyenne des "
    "28 derniers jours, moyenne des 28 derniers jours avec profil de la semaine"
)
# Méthodes candidates, dans l'ordre de préférence en cas d'égalité. La base naïve n'en fait PAS partie :
# le modèle doit la battre, pas la recopier.
CANDIDATES: tuple[str, ...] = ("holt_winters", "moyenne_28j", "moyenne_28j_profil")
VALIDATION_FOLDS = 6  # semaines de validation prises À LA FIN DE L'APPRENTISSAGE (jamais dans la période testée)


@dataclass(frozen=True)
class HWParams:
    alpha: float
    beta: float
    gamma: float
    phi: float


@dataclass
class ForecastResult:
    """Prévision de plusieurs séries à la fois (une ligne par série)."""

    forecast: FloatArray  # (S, horizon), unités par jour, >= 0
    params: list[HWParams]
    fitted_mae: FloatArray  # (S,) erreur à un pas sur l'apprentissage
    methods: list[str] = field(default_factory=list)  # méthode retenue pour chaque série (forecast_model)

    def daily_mean(self) -> FloatArray:
        return np.asarray(self.forecast.mean(axis=1), dtype=np.float64)


def _as_matrix(series: Any) -> FloatArray:
    arr = np.asarray(series, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[None, :]
    if arr.ndim != 2:
        raise ValueError("séries attendues sous forme (n_series, n_jours)")
    return np.nan_to_num(arr, nan=0.0)


def holt_winters(
    series: Any,
    horizon: int,
    season: int = SEASON,
    grid: tuple[tuple[float, float, float, float], ...] = DEFAULT_GRID,
) -> ForecastResult:
    """Ajuste Holt-Winters additif sur chaque série (vectorisé : séries x grille) et prévoit `horizon` jours.

    Il faut au moins 2 cycles complets (14 jours) ; sinon la prévision est la moyenne des derniers jours.
    """
    y = _as_matrix(series)
    n_series, n_obs = y.shape
    if horizon < 1:
        raise ValueError("horizon >= 1")
    if n_obs < 2 * season:
        mean = y[:, -season:].mean(axis=1) if n_obs else np.zeros(n_series)
        return ForecastResult(
            forecast=np.repeat(mean[:, None], horizon, axis=1),
            params=[HWParams(1.0, 0.0, 0.0, 1.0)] * n_series,
            fitted_mae=np.zeros(n_series),
        )

    g = np.asarray(grid, dtype=np.float64)  # (G, 4)
    alpha, beta, gamma, phi = (g[:, i][:, None] for i in range(4))  # (G, 1) chacun
    n_grid = len(g)

    # Initialisation classique : niveau = moyenne du 1er cycle, tendance = écart entre les 2 premiers cycles.
    first, second = y[:, :season], y[:, season : 2 * season]
    level = np.broadcast_to(first.mean(axis=1), (n_grid, n_series)).copy()
    trend = np.broadcast_to((second.mean(axis=1) - first.mean(axis=1)) / season, (n_grid, n_series)).copy()
    seasonal = np.broadcast_to(
        (first - first.mean(axis=1, keepdims=True)).T[:, None, :], (season, n_grid, n_series)
    ).copy()

    abs_err = np.zeros((n_grid, n_series))
    n_err = 0
    for t in range(season, n_obs):
        obs = y[:, t]  # (S,)
        s_old = seasonal[t % season]
        pred = level + phi * trend + s_old
        if t >= 2 * season:  # le 2e cycle sert encore à stabiliser l'initialisation
            abs_err += np.abs(obs - np.maximum(pred, 0.0))
            n_err += 1
        new_level = alpha * (obs - s_old) + (1 - alpha) * (level + phi * trend)
        trend = beta * (new_level - level) + (1 - beta) * phi * trend
        seasonal[t % season] = gamma * (obs - new_level) + (1 - gamma) * s_old
        level = new_level

    mae = abs_err / max(n_err, 1)
    best = mae.argmin(axis=0)  # (S,) meilleur jeu de paramètres pour chaque série
    cols = np.arange(n_series)
    lvl, trd = level[best, cols], trend[best, cols]
    ph = g[best, 3]
    out = np.empty((n_series, horizon))
    damp = np.zeros(n_series)
    for h in range(1, horizon + 1):
        damp = damp + ph**h
        season_idx = (n_obs + h - 1) % season
        out[:, h - 1] = lvl + damp * trd + seasonal[season_idx, best, cols]
    params = [HWParams(*map(float, g[b])) for b in best]
    return ForecastResult(forecast=np.maximum(out, 0.0), params=params, fitted_mae=mae[best, cols])


def winsorize(series: Any, window: int = 28, k: float = 3.0) -> FloatArray:
    """Écrête les pics isolés (soldes, opérations) avant l'ajustement : médiane glissante + k x écart robuste.

    Un pic d'un jour est imprévisible pour un modèle de lissage ; le laisser dans l'historique gonfle le niveau et
    fait surestimer les jours suivants. Écart robuste = max(MAD, racine(médiane + 1)) : sur des petits volumes
    (articles), la variation naturelle d'un comptage n'est pas prise pour un pic. Seul l'APPRENTISSAGE est écrêté :
    l'erreur mesurée et les données affichées restent les vraies ventes.
    """
    y = _as_matrix(series).copy()
    for t in range(y.shape[1]):
        past = y[:, max(0, t - window) : t + 1]
        med = np.median(past, axis=1)
        mad = np.median(np.abs(past - med[:, None]), axis=1) * 1.4826
        scale = np.maximum(mad, np.sqrt(med + 1.0))
        y[:, t] = np.minimum(y[:, t], med + k * scale)
    return y


def hw_clipped(series: Any, horizon: int, season: int = SEASON) -> ForecastResult:
    """Holt-Winters ajusté sur l'historique aux pics écrêtés."""
    return holt_winters(winsorize(series), horizon, season)


def seasonal_moving_average(series: Any, horizon: int, window: int = 28, season: int = SEASON) -> FloatArray:
    """Moyenne des `window` derniers jours + écart moyen de chaque jour de la semaine sur cette même fenêtre."""
    y = _as_matrix(series)
    n_obs = y.shape[1]
    w = min(window - window % season, n_obs - n_obs % season)
    if w < season:
        return moving_average(y, horizon, window)
    recent = y[:, -w:]
    mean = recent.mean(axis=1, keepdims=True)
    # w est un multiple de 7 : la colonne j du profil est le même jour de la semaine que le jour futur j, j + 7...
    profile = recent.reshape(y.shape[0], w // season, season).mean(axis=1) - mean  # (S, 7)
    idx = np.arange(horizon) % season
    return np.asarray(np.maximum(mean + profile[:, idx], 0.0), dtype=np.float64)


def _candidate_forecasts(y: FloatArray, horizon: int, season: int) -> tuple[FloatArray, ForecastResult]:
    """(C, S, horizon) : prévision de chaque méthode candidate, + l'ajustement Holt-Winters (paramètres)."""
    hw = hw_clipped(y, horizon, season)
    preds = {
        "holt_winters": hw.forecast,
        "moyenne_28j": moving_average(y, horizon),
        "moyenne_28j_profil": seasonal_moving_average(y, horizon, season=season),
    }
    return np.stack([preds[name] for name in CANDIDATES]), hw


def forecast_model(series: Any, horizon: int, season: int = SEASON) -> ForecastResult:
    """Modèle retenu (US-21) : sélection de méthode PAR SÉRIE sur ses propres semaines passées.

    On masque les VALIDATION_FOLDS dernières semaines de l'historique reçu, on prévoit chacune avec chaque
    méthode candidate à partir de ce qui la précède, et on garde, série par série, la méthode à la plus petite
    erreur. Elle est ensuite réajustée sur tout l'historique pour prévoir l'avenir. Seul l'historique reçu
    sert : dans un backtest, la période testée n'intervient jamais dans le choix.
    Historique trop court pour valider : Holt-Winters seul.
    """
    y = _as_matrix(series)
    n_series, n_obs = y.shape
    val_h = season
    if n_obs < VALIDATION_FOLDS * val_h + 4 * season:
        result = hw_clipped(y, horizon, season)
        result.methods = ["holt_winters"] * n_series
        return result
    val_err = np.zeros((len(CANDIDATES), n_series))
    for k in range(VALIDATION_FOLDS, 0, -1):
        cut = n_obs - k * val_h
        preds, _ = _candidate_forecasts(y[:, :cut], val_h, season)
        val_err += np.abs(preds - y[None, :, cut : cut + val_h]).mean(axis=2)
    best = val_err.argmin(axis=0)  # (S,), égalité -> la première candidate (Holt-Winters)
    preds, hw = _candidate_forecasts(y, horizon, season)
    hw.forecast = np.asarray(preds[best, np.arange(n_series)], dtype=np.float64)
    hw.methods = [CANDIDATES[b] for b in best]
    return hw


def naive_last_week(series: Any, horizon: int, season: int = SEASON) -> FloatArray:
    """Base naïve imposée : on répète la semaine précédente (jour pour jour)."""
    y = _as_matrix(series)
    last = y[:, -season:]
    reps = int(np.ceil(horizon / season))
    return np.asarray(np.tile(last, reps)[:, :horizon], dtype=np.float64)


def moving_average(series: Any, horizon: int, window: int = 28) -> FloatArray:
    y = _as_matrix(series)
    mean = y[:, -window:].mean(axis=1)
    return np.repeat(mean[:, None], horizon, axis=1)


@dataclass
class BacktestReport:
    level: str
    n_series: int
    folds: int
    horizon_days: int
    mae: dict[str, float]  # unités par jour, moyennées sur séries x plis x jours
    mae_weekly_total: dict[str, float]  # erreur sur le total de la semaine
    wins_vs_naive_pct: float  # part des séries où le modèle bat la base naïve
    improvement_vs_naive_pct: float
    beats_naive: bool
    method: str = METHOD_LABEL
    methods_chosen_pct: dict[str, float] = field(default_factory=dict)  # part des choix (séries x plis)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def backtest(
    series: Any, horizon: int = 7, folds: int = 4, level: str = "série", season: int = SEASON
) -> BacktestReport:
    """Backtest à origine glissante sur les `folds` x `horizon` derniers jours masqués."""
    y = _as_matrix(series)
    n_series, n_obs = y.shape
    if n_obs < folds * horizon + 4 * season:
        raise ValueError(f"historique trop court : {n_obs} jours pour {folds} plis de {horizon} jours")
    errs: dict[str, list[FloatArray]] = {"modele": [], "naive_semaine_precedente": [], "moyenne_mobile_28j": []}
    week_errs: dict[str, list[FloatArray]] = {k: [] for k in errs}
    chosen: list[str] = []
    for k in range(folds, 0, -1):
        cut = n_obs - k * horizon
        train, test = y[:, :cut], y[:, cut : cut + horizon]
        fitted = forecast_model(train, horizon, season)
        chosen += fitted.methods
        preds = {
            "modele": fitted.forecast,
            "naive_semaine_precedente": naive_last_week(train, horizon, season),
            "moyenne_mobile_28j": moving_average(train, horizon),
        }
        for name, pred in preds.items():
            errs[name].append(np.abs(pred - test).mean(axis=1))  # (S,)
            week_errs[name].append(np.abs(pred.sum(axis=1) - test.sum(axis=1)))
    per_series = {name: np.mean(np.stack(v), axis=0) for name, v in errs.items()}  # (S,)
    mae = {name: round(float(v.mean()), 4) for name, v in per_series.items()}
    mae_week = {name: round(float(np.mean(np.stack(v))), 3) for name, v in week_errs.items()}
    wins = float(np.mean(per_series["modele"] < per_series["naive_semaine_precedente"])) * 100
    naive = mae["naive_semaine_precedente"]
    improvement = (naive - mae["modele"]) / naive * 100 if naive else 0.0
    return BacktestReport(
        level=level,
        n_series=n_series,
        folds=folds,
        horizon_days=horizon,
        mae=mae,
        mae_weekly_total=mae_week,
        wins_vs_naive_pct=round(wins, 1),
        improvement_vs_naive_pct=round(improvement, 1),
        beats_naive=mae["modele"] < naive,
        methods_chosen_pct={m: round(100 * chosen.count(m) / len(chosen), 1) for m in CANDIDATES} if chosen else {},
    )


def series_mae(series: Any, horizon: int = 7, folds: int = 4) -> tuple[float, float] | None:
    """MAE (modèle, naïve) d'UNE série : sert à citer la fiabilité de la prévision dans une explication."""
    y = _as_matrix(series)
    try:
        report = backtest(y, horizon, folds)
    except ValueError:
        return None
    return report.mae["modele"], report.mae["naive_semaine_precedente"]
