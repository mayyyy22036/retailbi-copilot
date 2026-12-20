"""Service des analyses avancées : hausses (US-17), prévision (US-21), alertes (US-16), explications (US-22).

Indépendant du moteur Text-to-SQL (aucun import de text_to_sql.py) : il reçoit un exécuteur SQL en lecture seule
et produit soit des résultats JSON (routes GET), soit des paquets SSE au format du frontend S5 (routes de streaming
et branchement facultatif dans /api/v1/chat/stream).
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

from app.services.analytics import narrative
from app.services.analytics.common import (
    AXES,
    DEFAULT_LAST_DATE,
    SQLExecutor,
    ascii_lower,
    compare_windows,
    date_key,
    detect_axis,
    detect_granularity,
    env_float,
    from_key,
    sql_literal,
)
from app.services.analytics.forecast import forecast_model, series_mae
from app.services.analytics.stock_alerts import (
    DEFAULT_THRESHOLD_DAYS,
    FORECAST_HORIZON,
    StockAlert,
    compute_alerts,
    daily_sales_sql,
    dense_matrix,
    history_bounds,
    latest_stock_sql,
)
from app.services.analytics.trends import (
    Direction,
    TrendResult,
    build_trend_sql,
    describe_trends,
    market_growth,
    parse_trend_rows,
)

logger = logging.getLogger("retailbi.analytics")
ROOT = Path(__file__).resolve().parents[3]
RULES_PATH = ROOT / "data" / "raw" / "corpus" / narrative.RULES_DOC
Packet = dict[str, Any]
# Volume minimal sur la période précédente pour classer un élément (échantillon de 5 % des clients)
DEFAULT_MIN_UNITS = {"jour": 3, "semaine": 5, "28j": 10, "mois": 10, "trimestre": 20}


def rules_section(title: str) -> str:
    """Texte d'une section du document de règles (cité dans le Source Drawer)."""
    try:
        text = RULES_PATH.read_text(encoding="utf-8")
    except OSError:
        return title
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, flags=re.M | re.S)
    return match.group(1).strip() if match else title


# --------------------------------------------------------------------------- #
# Intentions reconnues dans une question en français (sans LLM)
# --------------------------------------------------------------------------- #
IntentKind = Literal["trends", "forecast", "alerts", "explain_alert"]
TREND_WORDS = (
    "en hausse",
    "en progression",
    "qui progress",
    "progressent",
    "qui monte",
    "en croissance",
    "decoll",
    "tendance",
    "en baisse",
    "qui recul",
    "reculent",
    "en declin",
    "qui chute",
)
FORECAST_WORDS = (
    "prevision",
    "prevoi",
    "prevu",
    "va-t-on vendre",
    "allons-nous vendre",
    "a venir",
    "prochains jours",
    "prochaine semaine",
    "prochaines semaines",
    "semaine prochaine",
)
ALERT_WORDS = ("alerte", "rupture", "couverture de stock", "stock critique", "manquer de stock", "risque de stock")
ARTICLE_ID_RE = re.compile(r"\b(\d{9,10})\b")


@dataclass
class Intent:
    kind: IntentKind
    article_id: int | None = None
    axis: str = "article"
    granularity: str = "28j"
    direction: Direction = "hausse"
    horizon: int = FORECAST_HORIZON
    name_query: str = ""
    extras: dict[str, Any] = field(default_factory=dict)


def detect_intent(question: str) -> Intent | None:
    q = ascii_lower(question)
    match = ARTICLE_ID_RE.search(q)
    article_id = int(match.group(1)) if match else None
    if any(w in q for w in ALERT_WORDS):
        if article_id or any(w in q for w in ("pourquoi", "explique", "detail", "comment se fait")):
            return Intent("explain_alert", article_id=article_id, name_query=q)
        return Intent("alerts")
    if any(w in q for w in FORECAST_WORDS):
        horizon = FORECAST_HORIZON
        days = re.search(r"(\d{1,2})\s*(?:[a-z]+\s+)?(jours?|semaines?)\b", q)
        if days:
            horizon = int(days.group(1)) * (7 if days.group(2).startswith("semaine") else 1)
        elif "mois" in q:
            horizon = 28
        return Intent("forecast", article_id=article_id, horizon=min(max(horizon, 1), 28), name_query=q)
    if any(w in q for w in TREND_WORDS):
        direction: Direction = "baisse" if any(w in q for w in ("baisse", "recul", "declin", "chute")) else "hausse"
        return Intent("trends", axis=detect_axis(q).key, granularity=detect_granularity(q), direction=direction)
    return None


# --------------------------------------------------------------------------- #
# Service
# --------------------------------------------------------------------------- #
@dataclass
class AlertsSnapshot:
    computed_at: float
    ref: dt.date
    threshold_days: float
    tracked_articles: int
    alerts: list[StockAlert]
    forecast_by_id: dict[int, float]
    sql: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "reference_date": self.ref.isoformat(),
            "threshold_days": self.threshold_days,
            "tracked_articles": self.tracked_articles,
            "alert_count": len(self.alerts),
            "synthetic_stock": True,
            "alerts": [a.to_dict() for a in self.alerts],
            "sql": self.sql,
        }


@dataclass
class ForecastView:
    scope: str
    reference_date: str
    horizon_days: int
    history: list[dict[str, Any]]
    forecast: list[dict[str, Any]]
    last_7d_units: float
    forecast_total: float
    backtest_mae: dict[str, float] | None
    method: str
    sql: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AnalyticsService:
    def __init__(self, executor: SQLExecutor, cache_seconds: float | None = None) -> None:
        self.executor = executor
        self.cache_seconds = env_float("ALERTS_CACHE_SECONDS", 900) if cache_seconds is None else cache_seconds
        self._last_date: dt.date | None = None
        self._alerts: dict[float, AlertsSnapshot] = {}
        self._names: dict[str, list[str]] = {}

    # ---------------- données de base ----------------
    async def last_date(self) -> dt.date:
        if self._last_date is None:
            try:
                _, rows = await self.executor.run("SELECT max(date_key) FROM fact_sales")
                self._last_date = from_key(rows[0][0]) if rows and rows[0][0] else DEFAULT_LAST_DATE
            except Exception as exc:  # noqa: BLE001
                logger.warning("Dernière date non lue (%s) : %s par défaut", type(exc).__name__, DEFAULT_LAST_DATE)
                self._last_date = DEFAULT_LAST_DATE
        return self._last_date

    async def names(self, axis: str) -> list[str]:
        """Valeurs distinctes d'un axe court (catégories, couleurs) pour reconnaître un nom dans une question."""
        if axis not in self._names:
            expr = AXES[axis].expr
            _, rows = await self.executor.run(
                f"SELECT DISTINCT {expr} FROM dim_article a WHERE {expr} IS NOT NULL ORDER BY 1"
            )
            self._names[axis] = [str(r[0]) for r in rows]
        return self._names[axis]

    # ---------------- US-17 ----------------
    async def trends(
        self,
        axis: str = "article",
        granularity: str = "28j",
        direction: Direction = "hausse",
        min_units: int | None = None,
        top_n: int = 10,
    ) -> TrendResult:
        min_units = min_units or DEFAULT_MIN_UNITS[granularity]
        ax = AXES[axis]
        prev, cur = compare_windows(granularity, await self.last_date())
        sql = build_trend_sql(ax, prev, cur, direction, min_units, top_n)
        columns, rows = await self.executor.run(sql)
        parsed, total_before, total_after = parse_trend_rows(columns, rows)
        return TrendResult(
            axis=axis,
            direction=direction,
            granularity=granularity,
            previous={"start": prev.start.isoformat(), "end": prev.end.isoformat(), "label": prev.label},
            recent={"start": cur.start.isoformat(), "end": cur.end.isoformat(), "label": cur.label},
            min_units=min_units,
            total_before=total_before,
            total_after=total_after,
            market_growth_pct=market_growth(total_before, total_after, prev, cur),
            rows=parsed,
            sql=sql,
        )

    # ---------------- US-21 ----------------
    async def forecast(
        self, article_id: int | None = None, axis: str | None = None, value: str | None = None, horizon: int = 7
    ) -> ForecastView:
        ref = await self.last_date()
        start, start_key, end_key = history_bounds(ref)
        joins, where, scope = "", "", "l'ensemble des ventes"
        if article_id is not None:
            where, scope = f" AND s.article_id = {int(article_id)}", f"l'article {int(article_id)}"
        elif axis and value:
            joins = " JOIN dim_article a ON a.article_id = s.article_id"
            where = f" AND {AXES[axis].expr} = {sql_literal(value)}"
            scope = f"la {AXES[axis].singular} « {value} »"
        sql = (
            f"-- Ventes quotidiennes : {scope}\n"
            f"SELECT s.date_key, SUM(s.quantity) AS unites\nFROM fact_sales s{joins}\n"
            f"WHERE s.date_key BETWEEN {start_key} AND {end_key}{where}\nGROUP BY s.date_key\nORDER BY s.date_key"
        )
        _, rows = await self.executor.run(sql)
        series = dense_matrix([[0, k, u] for k, u in rows], [0], start, ref)[0]
        result = forecast_model(series, horizon)
        mae = series_mae(series)
        days = [start + dt.timedelta(days=i) for i in range(len(series))]
        return ForecastView(
            scope=scope,
            reference_date=ref.isoformat(),
            horizon_days=horizon,
            history=[{"date": d.isoformat(), "units": float(v)} for d, v in zip(days[-56:], series[-56:])],
            forecast=[
                {"date": (ref + dt.timedelta(days=i + 1)).isoformat(), "units": round(float(v), 2)}
                for i, v in enumerate(result.forecast[0])
            ],
            last_7d_units=float(series[-7:].sum()),
            forecast_total=round(float(result.forecast[0].sum()), 1),
            backtest_mae={"modele": mae[0], "naive_semaine_precedente": mae[1]} if mae else None,
            method=narrative.METHOD_LABEL,
            sql=sql,
        )

    # ---------------- US-16 ----------------
    async def alerts(self, threshold_days: float | None = None, force: bool = False) -> AlertsSnapshot:
        threshold = threshold_days or env_float("ALERT_COVERAGE_DAYS", DEFAULT_THRESHOLD_DAYS)
        cached = self._alerts.get(threshold)
        if cached and not force and time.monotonic() - cached.computed_at < self.cache_seconds:
            return cached
        ref = await self.last_date()
        start, start_key, end_key = history_bounds(ref)
        stock_sql = latest_stock_sql(end_key)
        sales_sql = daily_sales_sql(start_key, end_key)
        stock_cols, stock_rows = await self.executor.run(stock_sql)
        _, sales_rows = await self.executor.run(sales_sql)
        ids = [int(r[0]) for r in stock_rows]
        matrix = dense_matrix(sales_rows, ids, start, ref)
        alerts, forecast_by_id = compute_alerts(stock_cols, stock_rows, matrix, ids, ref, threshold)
        snap = AlertsSnapshot(
            time.monotonic(), ref, threshold, len(ids), alerts, forecast_by_id, [stock_sql, sales_sql]
        )
        self._alerts[threshold] = snap
        return snap

    # ---------------- US-22 : flux SSE ----------------
    async def stream_explain(self, article_id: int | None, question: str = "") -> AsyncIterator[Packet]:
        t0 = time.perf_counter()
        yield {"type": "status", "step": "sql", "message": "Calcul des stocks, des ventes et de la prévision..."}
        snap = await self.alerts()
        alert = self._find_alert(snap, article_id, question)
        if alert is None:
            text = (
                f"L'article {article_id} n'est pas en alerte : sa couverture de stock dépasse le seuil de "
                f"{snap.threshold_days:g} jours, ou il ne fait pas partie des {snap.tracked_articles} articles suivis "
                "en stock [1][3]."
                if article_id
                else "Je n'ai pas reconnu l'article. Indiquez son numéro (9 ou 10 chiffres), par exemple depuis "
                "la liste des alertes."
            )
            async for p in self._answer(text, [self._stock_citation(snap)], t0):
                yield p
            return
        ref_key = date_key(snap.ref)
        start, start_key, _ = history_bounds(snap.ref)
        sql = latest_stock_sql(ref_key, alert.article_id)
        cols, rows = await self.executor.run(sql)
        yield {"type": "sql", "sql": sql, "tables": ["fact_stock", "fact_sales", "dim_article"]}
        yield {"type": "rows", "columns": cols, "rows": rows, "row_count": len(rows), "synthetic": True}
        _, sales_rows = await self.executor.run(daily_sales_sql(start_key, ref_key, alert.article_id))
        series = dense_matrix(sales_rows, [alert.article_id], start, snap.ref)[0]
        mae = series_mae(series)
        ctx = narrative.AlertContext(alert, mae, snap.ref)
        citations = [
            narrative.sql_citation(1, sql, cols, rows, True),
            narrative.forecast_citation(2, f"article {alert.article_id}", alert.forecast_daily, 7, mae),
            narrative.rules_citation(3, "Alertes de rupture proche", rules_section("Alertes de rupture proche")),
        ]
        async for p in self._answer(narrative.explain_alert_text(ctx), citations, t0):
            yield p

    async def stream_ask(self, question: str, intent: Intent | None = None) -> AsyncIterator[Packet]:
        """Répond à une question d'analyse avancée reconnue par detect_intent (sinon message d'aide)."""
        intent = intent or detect_intent(question)
        t0 = time.perf_counter()
        if intent is None:
            async for p in self._answer(
                "Je sais répondre ici aux questions sur ce qui est en hausse ou en baisse, aux prévisions de ventes "
                "et aux alertes de stock.",
                [],
                t0,
            ):
                yield p
            return
        if intent.kind == "explain_alert":
            async for p in self.stream_explain(intent.article_id, intent.name_query):
                yield p
            return
        yield {"type": "status", "step": "sql", "message": "Calcul en cours sur PostgreSQL (lecture seule)..."}
        if intent.kind == "alerts":
            snap = await self.alerts()
            text = narrative.alerts_summary_text(snap.alerts, snap.threshold_days, snap.tracked_articles, snap.ref)
            rows = [
                [a.article_id, a.name, a.level, a.stock_estimated, a.forecast_daily, a.coverage_days]
                for a in snap.alerts
            ]
            cols = ["article", "nom", "niveau", "stock_estime", "ventes_prevues_jour", "couverture_jours"]
            yield {"type": "sql", "sql": snap.sql[0], "tables": ["fact_stock", "fact_sales", "dim_article"]}
            yield {"type": "rows", "columns": cols, "rows": rows, "row_count": len(rows), "synthetic": True}
            citations = [
                narrative.sql_citation(1, snap.sql[0], cols, rows, True),
                narrative.doc_citation(
                    2, "prevision", "Prévision des ventes (US-21)", "Prévision", rules_section("Prévision des ventes")
                ),
                narrative.rules_citation(3, "Alertes de rupture proche", rules_section("Alertes de rupture proche")),
            ]
            async for p in self._answer(text, citations, t0):
                yield p
            return
        if intent.kind == "trends":
            result = await self.trends(intent.axis, intent.granularity, intent.direction)
            cols = ["rang", "libelle", "unites_avant", "unites_apres", "croissance_pct"]
            rows = [[r.rank, r.label, r.units_before, r.units_after, r.growth_pct] for r in result.rows]
            yield {"type": "sql", "sql": result.sql, "tables": ["fact_sales", "dim_article"]}
            yield {"type": "rows", "columns": cols, "rows": rows, "row_count": len(rows), "synthetic": False}
            citations = [
                narrative.sql_citation(1, result.sql, cols, rows, False),
                narrative.rules_citation(
                    2, "Produits et couleurs en hausse", rules_section("Produits et couleurs en hausse")
                ),
            ]
            async for p in self._answer(describe_trends(result, AXES[intent.axis]), citations, t0):
                yield p
            return
        # prévision
        axis, value = await self._forecast_scope(intent.name_query)
        view = await self.forecast(intent.article_id, axis, value, intent.horizon)
        mae = (
            (view.backtest_mae["modele"], view.backtest_mae["naive_semaine_precedente"]) if view.backtest_mae else None
        )
        cols, rows = ["jour", "unites_prevues"], [[f["date"], f["units"]] for f in view.forecast]
        yield {"type": "sql", "sql": view.sql, "tables": ["fact_sales"]}
        yield {"type": "rows", "columns": cols, "rows": rows, "row_count": len(rows), "synthetic": False}
        citations = [
            narrative.sql_citation(1, view.sql, cols, rows, False),
            narrative.forecast_citation(2, view.scope, view.forecast_total / view.horizon_days, view.horizon_days, mae),
        ]
        text = narrative.forecast_text(
            view.scope,
            view.last_7d_units,
            view.forecast_total,
            view.horizon_days,
            mae,
            dt.date.fromisoformat(view.reference_date),
        )
        async for p in self._answer(text, citations, t0):
            yield p

    # ---------------- outils internes ----------------
    async def _forecast_scope(self, question: str) -> tuple[str | None, str | None]:
        """Reconnaît une catégorie ou une couleur citée dans la question (nom le plus long d'abord)."""
        q = ascii_lower(question)
        for axis in ("categorie", "couleur"):
            try:
                names = await self.names(axis)
            except Exception:  # noqa: BLE001
                continue
            for name in sorted(names, key=len, reverse=True):
                if len(name) >= 3 and re.search(rf"\b{re.escape(ascii_lower(name))}\b", q):
                    return axis, name
        return None, None

    @staticmethod
    def _find_alert(snap: AlertsSnapshot, article_id: int | None, question: str) -> StockAlert | None:
        if article_id is not None:
            return next((a for a in snap.alerts if a.article_id == article_id), None)
        q = ascii_lower(question)
        named = [a for a in snap.alerts if len(a.name) >= 4 and ascii_lower(a.name) in q]
        return max(named, key=lambda a: len(a.name)) if named else None

    @staticmethod
    def _stock_citation(snap: AlertsSnapshot) -> Packet:
        rows = [[a.article_id, a.name, a.coverage_days] for a in snap.alerts]
        return narrative.sql_citation(1, snap.sql[0], ["article", "nom", "couverture_jours"], rows, True)

    @staticmethod
    async def _answer(text: str, citations: list[Packet], t0: float) -> AsyncIterator[Packet]:
        if citations:
            yield {"type": "sources", "citations": citations}
        yield {"type": "status", "step": "generating", "message": "Rédaction de la réponse..."}
        ttft = None
        for chunk in narrative.word_chunks(text):
            if ttft is None:
                ttft = round((time.perf_counter() - t0) * 1000, 1)
            yield {"type": "token", "content": chunk}
        total = round((time.perf_counter() - t0) * 1000, 1)
        yield {
            "type": "done",
            "total_latency_ms": total,
            "ttft_ms": ttft,
            "answer_kind": "sql",
            "average_confidence": None,
            "timings": {"analytics_ms": total},
        }


def alerts_matrix_stats(snapshot: AlertsSnapshot) -> dict[str, Any]:
    """Petit résumé chiffré (pour le script planifié et les journaux)."""
    levels = [a.level for a in snapshot.alerts]
    return {
        "reference_date": snapshot.ref.isoformat(),
        "tracked": snapshot.tracked_articles,
        "alerts": len(levels),
        "rupture": levels.count("rupture"),
        "critique": levels.count("critique"),
        "alerte": levels.count("alerte"),
        "median_forecast_daily": round(float(np.median(list(snapshot.forecast_by_id.values()))), 2)
        if snapshot.forecast_by_id
        else None,
    }
