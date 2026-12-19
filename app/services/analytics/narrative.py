"""Rédaction des réponses (français, sans nom de colonne) et paquets SSE au format du frontend de la séance 5.

Les réponses sont rédigées À PARTIR DES CHIFFRES CALCULÉS, sans LLM : aucun chiffre ne peut être inventé
(fidélité de 100 % par construction), le premier mot arrive dès que le SQL a répondu, et les tests n'appellent
aucun modèle. Chaque affirmation chiffrée cite sa source : [1] la requête SQL, [2] la prévision, [3] la règle.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from app.services.analytics.common import fr_date, fr_number, fr_pct, fr_units
from app.services.analytics.forecast import METHOD_LABEL
from app.services.analytics.stock_alerts import StockAlert

RULES_DOC = "regles_alertes_prevision.md"
LEVEL_LABEL = {"rupture": "en rupture", "critique": "en alerte critique", "alerte": "en alerte"}


# --------------------------------------------------------------------------- #
# Citations (même forme que ChunkCitation dans frontend/lib/types.ts)
# --------------------------------------------------------------------------- #
def sql_citation(index: int, sql: str, columns: list[str], rows: list[list[Any]], synthetic: bool) -> dict[str, Any]:
    tables = sorted(set(re.findall(r"\b(fact_\w+|dim_\w+)\b", sql)))
    return {
        "index": index,
        "chunk_id": f"sql-{index}",
        "document_id": "PostgreSQL (schéma retail, lecture seule)",
        "score": None,
        "content_snippet": sql,
        "metadata": {
            "kind": "sql",
            "tables": tables,
            "columns": columns,
            "rows": rows[:50],
            "row_count": len(rows),
            "synthetic": synthetic,
        },
    }


def doc_citation(index: int, chunk_id: str, document_id: str, section: str, text: str) -> dict[str, Any]:
    return {
        "index": index,
        "chunk_id": chunk_id,
        "document_id": document_id,
        "score": None,
        "content_snippet": text,
        "metadata": {"kind": "document", "section": section, "chunk_content": text, "score_kind": "aucun"},
    }


def forecast_citation(
    index: int, scope: str, daily: float, horizon: int, mae: tuple[float, float] | None
) -> dict[str, Any]:
    lines = [
        f"Méthode : {METHOD_LABEL}.",
        f"Série prévue : {scope}.",
        f"Ventes prévues : {fr_number(daily, 2)} unités par jour en moyenne sur les {horizon} prochains jours.",
    ]
    if mae:
        lines.append(
            f"Backtest (4 dernières semaines masquées) : erreur moyenne {fr_number(mae[0], 2)} unité/jour, "
            f"contre {fr_number(mae[1], 2)} pour la base naïve (semaine précédente répétée)."
        )
    return doc_citation(index, "prevision", "Prévision des ventes (US-21)", "Prévision", "\n".join(lines))


def rules_citation(index: int, section: str, text: str) -> dict[str, Any]:
    return doc_citation(index, f"{RULES_DOC}#{section}", RULES_DOC, section, text)


# --------------------------------------------------------------------------- #
# Explication d'une alerte (US-22)
# --------------------------------------------------------------------------- #
@dataclass
class AlertContext:
    alert: StockAlert
    mae: tuple[float, float] | None
    ref: dt.date
    horizon: int = 7


def _pct_change(after: float, before: float) -> float | None:
    return None if before <= 0 else round(100.0 * (after - before) / before, 1)


def explain_alert_text(ctx: AlertContext) -> str:
    a = ctx.alert
    who = f"**{a.name}**" + (f" (catégorie {a.category}, couleur {a.colour})" if a.category else "")
    snap = dt.date.fromisoformat(a.snapshot_date)
    status = LEVEL_LABEL[a.level]
    if a.level == "rupture":
        opening = (
            f"{who} est {status} : le stock estimé est à zéro au {fr_date(ctx.ref)}, alors que les ventes prévues "
            f"sont de {fr_units(a.forecast_daily, 1)} par jour [1][2]."
        )
    else:
        opening = (
            f"{who} est {status} : il reste environ {fr_units(a.stock_estimated)}, soit "
            f"**{fr_number(a.coverage_days, 1)} jours** de ventes prévues, sous le seuil de "
            f"{fr_number(a.threshold_days, 0)} jours [1][2][3]."
        )
    trend = _pct_change(a.units_last_7d, a.units_prev_7d)
    lines = [
        opening,
        "",
        "**Pourquoi**",
        f"- **Stock** : {fr_units(a.stock_snapshot)} au relevé du {fr_date(snap, True)}, "
        f"{fr_units(a.sold_since_snapshot)} vendue{'s' if a.sold_since_snapshot >= 2 else ''} depuis, "
        f"d'où {fr_units(a.stock_estimated)} en stock estimé [1].",
        f"- **Ventes prévues** : {fr_units(a.forecast_daily, 1)} par jour sur les {ctx.horizon} prochains "
        "jours (lissage exponentiel saisonnier) [2]."
        + (
            f" Sur les 4 dernières semaines, l'erreur moyenne de cette prévision pour cet article est de "
            f"{fr_units(ctx.mae[0], 1)} par jour, contre {fr_number(ctx.mae[1], 1)} pour la méthode naïve "
            "(répéter la semaine précédente)."
            if ctx.mae
            else ""
        ),
        f"- **Rythme récent** : {fr_units(a.units_last_7d)} vendue{'s' if a.units_last_7d >= 2 else ''} sur les "
        "7 derniers jours"
        + (f", {fr_pct(trend)} par rapport aux 7 jours précédents [1]." if trend is not None else " [1]."),
    ]
    if a.level != "rupture":
        lines.append(
            f"- **Rupture estimée** : vers le {fr_date(dt.date.fromisoformat(a.stockout_date))} si le rythme prévu se "
            "confirme et sans réapprovisionnement [3]."
        )
    lines += [
        "",
        "**Pour aller plus loin** : comparer avec les ventes du même article il y a un an, ou vérifier si sa "
        "couleur ou sa catégorie est en hausse.",
        "",
        "**Périmètre** : stock **synthétique** (généré par un script à graine fixe, H&M ne publiant pas de stock) ; "
        "ventes de l'échantillon de 5 % des clients. Le copilote prévient, la décision de réapprovisionner reste "
        "humaine.",
    ]
    return "\n".join(lines)


def alerts_summary_text(alerts: list[StockAlert], threshold: float, tracked: int, ref: dt.date, top: int = 5) -> str:
    if not alerts:
        return (
            f"Aucun article n'est sous le seuil de {fr_number(threshold, 0)} jours de couverture au {fr_date(ref)} "
            f"(sur {fr_number(tracked)} articles suivis en stock) [1][3]."
        )
    counts = {lvl: sum(1 for a in alerts if a.level == lvl) for lvl in ("rupture", "critique", "alerte")}
    names = {"rupture": "en rupture", "critique": "critique{s}", "alerte": "en alerte"}
    detail = ", ".join(f"{n} {names[lvl].format(s='s' if n >= 2 else '')}" for lvl, n in counts.items() if n)
    lines = [
        f"**{fr_number(len(alerts))} articles** sur {fr_number(tracked)} suivis ont moins de "
        f"{fr_number(threshold, 0)} jours de stock prévu au {fr_date(ref)} ({detail}) [1][2][3].",
        "",
        "Les plus urgents :",
    ]
    for a in alerts[:top]:
        cover = "déjà en rupture" if a.level == "rupture" else f"soit {fr_number(a.coverage_days, 1)} jours"
        lines.append(
            f"- **{a.name}** ({a.article_id}) : {fr_units(a.stock_estimated)} en stock pour "
            f"{fr_number(a.forecast_daily, 1)} ventes prévues par jour, {cover}"
        )
    lines += [
        "",
        f"Demandez par exemple « pourquoi l'article {alerts[0].article_id} est-il en alerte ? » pour le détail.",
        "",
        "**Périmètre** : stock synthétique (généré, H&M ne publie pas de stock) ; la décision reste humaine.",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Prévision (US-21) rédigée
# --------------------------------------------------------------------------- #
def forecast_text(
    scope: str, last7: float, next_total: float, horizon: int, mae: tuple[float, float] | None, ref: dt.date
) -> str:
    change = _pct_change(next_total * 7 / horizon, last7)
    lines = [
        f"Pour {scope}, la prévision est de **{fr_units(next_total)}** sur les {horizon} jours qui suivent "
        f"le {fr_date(ref)}, soit {fr_number(next_total / horizon, 1)} par jour [1][2].",
        "",
        f"**Lecture** : {fr_units(last7)} sur les 7 derniers jours ; le rythme prévu est "
        + (
            f"de {fr_pct(change)} par rapport à ce rythme." if change is not None else "nouveau (aucune vente récente)."
        ),
    ]
    if mae:
        better = mae[0] < mae[1]
        lines.append(
            f"**Fiabilité** : sur les 4 dernières semaines masquées, l'erreur moyenne est de {fr_units(mae[0], 1)} "
            f"par jour, contre {fr_number(mae[1], 1)} en répétant simplement la semaine précédente"
            + (" : le modèle fait mieux [2]." if better else " : ici la méthode naïve fait aussi bien, prudence [2].")
        )
    lines += ["", "**Périmètre** : échantillon de 5 % des clients H&M ; la prévision ne connaît pas les promotions."]
    return "\n".join(lines)


def word_chunks(text: str, size: int = 3) -> Iterator[str]:
    """Découpe en petits morceaux (quelques mots) pour un affichage progressif, comme un flux de LLM."""
    parts = re.findall(r"\S+\s*|\s+", text)
    for i in range(0, len(parts), size):
        yield "".join(parts[i : i + size])
