"""KPI automatisés (US-19) : définitions du glossaire + valeurs lues dans la vue matérialisée retail.mv_kpi.

Règle du backlog : « définitions de chaque KPI identiques à celles du glossaire ». Les textes renvoyés par l'API
(définition + formule) sont donc LUS dans data/raw/corpus/glossaire_kpi.md au démarrage, jamais recopiés à la
main ; un test vérifie aussi que les formules SQL de sql/03_kpi_views.sql sont celles du glossaire.

Les 6 KPI :
    ca              Chiffre d'affaires (CA)       SUM(price)                         additif
    volume          Volume de ventes (unités)     COUNT(*)                           additif
    prix_moyen      Prix moyen                    CA / volume                        ratio
    panier_moyen    Panier moyen (proxy)          CA / paniers, panier = (client, jour)
    clients_actifs  Clients actifs                COUNT(DISTINCT customer_key)       NON additif (sur la période)
    rotation_stock  Rotation du stock             unités vendues / stock moyen       stock SYNTHÉTIQUE
La croissance (section « Croissance période sur période ») compare deux périodes COMPLÈTES de même grain.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol

ROOT = Path(__file__).resolve().parents[2]
GRAINS = ("jour", "semaine", "mois", "annee")
GRAIN_ALIASES = {
    "day": "jour",
    "week": "semaine",
    "month": "mois",
    "year": "annee",
    "année": "annee",
    "jours": "jour",
    "semaines": "semaine",
    "an": "annee",
    "annees": "annee",
}
CHANNELS = {0: "Tous canaux", 1: "Canal 1", 2: "Canal 2"}


@dataclass(frozen=True)
class KpiSpec:
    id: str
    heading: str  # titre de section du glossaire (comparaison sans accents ni casse)
    label: str
    unit: str
    additive: bool
    synthetic: bool = False
    decimals: int = 2


KPI_SPECS: tuple[KpiSpec, ...] = (
    KpiSpec("ca", "Chiffre d'affaires (CA)", "Chiffre d'affaires", "indice de prix (pas des euros)", True, decimals=2),
    KpiSpec("volume", "Volume de ventes (unités)", "Volume de ventes", "unités", True, decimals=0),
    KpiSpec("prix_moyen", "Prix moyen", "Prix moyen", "indice de prix", False, decimals=5),
    KpiSpec("panier_moyen", "Panier moyen (proxy)", "Panier moyen", "indice de prix par panier", False, decimals=4),
    KpiSpec("clients_actifs", "Clients actifs", "Clients actifs", "clients (échantillon 5 %)", False, decimals=0),
    KpiSpec(
        "rotation_stock",
        "Rotation du stock",
        "Rotation du stock",
        "fois sur la période",
        False,
        synthetic=True,
        decimals=3,
    ),
)
GROWTH_HEADING = "Croissance période sur période"


# --------------------------------------------------------------------------- #
# Glossaire
# --------------------------------------------------------------------------- #
def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower().replace("’", "'"))
    return re.sub(r"\s+", " ", "".join(c for c in text if not unicodedata.combining(c))).strip()


def glossary_path() -> Path:
    return Path(os.getenv("KPI_GLOSSARY_PATH", str(ROOT / "data" / "raw" / "corpus" / "glossaire_kpi.md")))


def parse_glossary(text: str) -> dict[str, dict[str, str]]:
    """Sections « ## Titre » -> {definition (1er paragraphe), formula (ligne Formule(s) :), notes, heading}."""
    sections: dict[str, dict[str, str]] = {}
    text = text.replace("\r\n", "\n")
    parts = re.split(r"^##\s+(.+?)\s*$", text, flags=re.MULTILINE)
    for i in range(1, len(parts) - 1, 2):
        heading, body = parts[i].strip(), parts[i + 1].strip()
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
        formula = next((p for p in paragraphs if re.match(r"^(Formules?|Règle)\s*:", p)), "")
        others = [p for p in paragraphs if p != formula]
        sections[_fold(heading)] = {
            "heading": heading,
            "definition": others[0] if others else "",
            "formula": re.sub(r"^(Formules?|Règle)\s*:\s*", "", formula),
            "notes": "\n\n".join(others[1:]),
        }
    return sections


def load_definitions(text: str | None = None) -> list[dict[str, Any]]:
    """Définitions des 6 KPI, telles qu'écrites dans le glossaire. Une section absente est signalée, pas inventée."""
    if text is None:
        path = glossary_path()
        text = path.read_text(encoding="utf-8") if path.exists() else ""
    sections = parse_glossary(text)
    out: list[dict[str, Any]] = []
    for spec in KPI_SPECS:
        section = sections.get(_fold(spec.heading))
        out.append(
            {
                "id": spec.id,
                "label": spec.label,
                "unit": spec.unit,
                "additive": spec.additive,
                "synthetic": spec.synthetic,
                "glossary_heading": section["heading"] if section else None,
                "definition": section["definition"] if section else None,
                "formula": section["formula"] if section else None,
                "notes": section["notes"] if section else None,
                "source": "glossaire_kpi.md" if section else "absent du glossaire",
            }
        )
    growth = sections.get(_fold(GROWTH_HEADING))
    out.append(
        {
            "id": "croissance",
            "label": "Croissance période sur période",
            "unit": "%",
            "additive": False,
            "synthetic": False,
            "glossary_heading": growth["heading"] if growth else None,
            "definition": growth["definition"] if growth else None,
            "formula": growth["formula"] if growth else None,
            "notes": growth["notes"] if growth else None,
            "source": "glossaire_kpi.md" if growth else "absent du glossaire",
        }
    )
    return out


# --------------------------------------------------------------------------- #
# Calculs (fonctions pures)
# --------------------------------------------------------------------------- #
def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _div(a: float | None, b: float | None) -> float | None:
    return None if a is None or not b else a / b


def _round(value: float | None, decimals: int) -> float | int | None:
    if value is None:
        return None
    return int(round(value)) if decimals == 0 else round(value, decimals)


def derive(row: dict[str, Any], channel: int = 0) -> dict[str, Any]:
    """Ligne de mv_kpi -> les 6 KPI (ratios calculés ici, à partir des sommes)."""
    ca = _num(row.get("ca"))
    volume = _num(row.get("volume"))
    paniers = _num(row.get("paniers"))
    stock = _num(row.get("stock_moyen"))
    stocked_units = _num(row.get("unites_articles_stockes"))
    rotation = _div(stocked_units, stock) if channel == 0 and row.get("stock_days") else None
    values = {
        "ca": ca,
        "volume": volume,
        "prix_moyen": _div(ca, volume),
        "panier_moyen": _div(ca, paniers),
        "clients_actifs": _num(row.get("clients_actifs")),
        "rotation_stock": rotation,
    }
    days_covered = int(row.get("days_covered") or 0)
    days_in_period = int(row.get("days_in_period") or 0)
    out: dict[str, Any] = {
        "period_start": _iso(row.get("period_start")),
        "period_end": _iso(row.get("period_end")),
        "complete": days_in_period > 0 and days_covered >= days_in_period,
        "days_covered": days_covered,
        "days_in_period": days_in_period,
        "paniers": _round(paniers, 0),
    }
    for spec in KPI_SPECS:
        out[spec.id] = _round(values[spec.id], spec.decimals)
    return out


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def growth_pct(current: float | None, previous: float | None) -> float | None:
    """Glossaire : croissance = (V_t - V_(t-1)) / V_(t-1) ; non définie si V_(t-1) = 0 (« ne pas afficher 100 % »)."""
    if current is None or previous is None or previous == 0:
        return None
    return round((current - previous) / previous * 100, 2)


def totals(rows: list[dict[str, Any]], channel: int = 0) -> dict[str, Any]:
    """Total d'une plage : sommes pour les KPI additifs, ratios recalculés ; clients actifs et rotation : None
    (non additifs : la somme des clients de chaque mois compterait plusieurs fois le même client)."""
    if not rows:
        return {}
    ca = sum(_num(r.get("ca")) or 0.0 for r in rows)
    volume = sum(_num(r.get("volume")) or 0.0 for r in rows)
    paniers = sum(_num(r.get("paniers")) or 0.0 for r in rows)
    result = {
        "ca": _round(ca, 2),
        "volume": _round(volume, 0),
        "paniers": _round(paniers, 0),
        "prix_moyen": _round(_div(ca, volume), 5),
        "panier_moyen": _round(_div(ca, paniers), 4),
        "clients_actifs": None,
        "rotation_stock": None,
        "non_additive": ["clients_actifs", "rotation_stock"],
    }
    if len(rows) == 1:
        single = derive(rows[0], channel)
        result["clients_actifs"] = single["clients_actifs"]
        result["rotation_stock"] = single["rotation_stock"]
        result["non_additive"] = []
    return result


def normalize_grain(grain: str) -> str:
    g = _fold(grain)
    g = GRAIN_ALIASES.get(g, g)
    if g not in GRAINS:
        raise ValueError(f"grain inconnu : {grain} (choix : {', '.join(GRAINS)})")
    return g


def summary(
    rows: list[dict[str, Any]], channel: int = 0, definitions: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Dernière période COMPLÈTE comparée à la période complète précédente (glossaire : mêmes durées, complètes)."""
    derived = sorted((derive(r, channel) for r in rows), key=lambda r: r["period_start"] or "")
    complete = [r for r in derived if r["complete"]]
    if not complete:
        return {"period": None, "previous_period": None, "kpis": [], "note": "aucune période complète"}
    last = complete[-1]
    previous = next((r for r in derived if r["period_end"] == _day_before(last["period_start"])), None)
    if previous is not None and not previous["complete"]:
        previous = None
    defs = {d["id"]: d for d in (definitions or [])}
    kpis = []
    for spec in KPI_SPECS:
        value, prev = last[spec.id], previous[spec.id] if previous else None
        kpis.append(
            {
                "id": spec.id,
                "label": spec.label,
                "unit": spec.unit,
                "value": value,
                "previous": prev,
                "growth_pct": growth_pct(value, prev),
                "synthetic": spec.synthetic,
                "formula": (defs.get(spec.id) or {}).get("formula"),
            }
        )
    return {
        "period": {"start": last["period_start"], "end": last["period_end"]},
        "previous_period": {"start": previous["period_start"], "end": previous["period_end"]} if previous else None,
        "kpis": kpis,
        "note": None if previous else "pas de période complète précédente : croissance non définie",
    }


def _day_before(iso: str | None) -> str | None:
    if not iso:
        return None
    return (date.fromisoformat(iso) - timedelta(days=1)).isoformat()


# --------------------------------------------------------------------------- #
# Accès aux données
# --------------------------------------------------------------------------- #
class KpiRepository(Protocol):
    async def fetch(self, grain: str, start: date | None, end: date | None, channel: int) -> list[dict[str, Any]]: ...
    async def data_range(self) -> dict[str, Any]: ...


KPI_SQL = """
SELECT grain, period_start, period_end, channel_id, days_covered, days_in_period, ca, volume, paniers,
       clients_actifs, unites_articles_stockes, stock_moyen, stock_days, refreshed_at
FROM mv_kpi
WHERE grain = :grain AND channel_id = :channel
  AND (CAST(:start AS date) IS NULL OR period_end >= CAST(:start AS date))
  AND (CAST(:end AS date) IS NULL OR period_start <= CAST(:end AS date))
ORDER BY period_start
"""
RANGE_SQL = "SELECT min(period_start), max(period_end), max(refreshed_at) FROM mv_kpi WHERE grain = 'jour'"


class PgKpiRepository:
    """Lecture de retail.mv_kpi avec le rôle LECTURE SEULE (requêtes paramétrées, aucun SQL généré)."""

    async def fetch(self, grain: str, start: date | None, end: date | None, channel: int) -> list[dict[str, Any]]:
        from sqlalchemy import text

        from app.db.database import get_reader_sessionmaker

        async with get_reader_sessionmaker()() as session:
            result = await session.execute(
                text(KPI_SQL), {"grain": grain, "channel": channel, "start": start, "end": end}
            )
            return [dict(row._mapping) for row in result]

    async def data_range(self) -> dict[str, Any]:
        from sqlalchemy import text

        from app.db.database import get_reader_sessionmaker

        async with get_reader_sessionmaker()() as session:
            row = (await session.execute(text(RANGE_SQL))).one()
        return {"first_day": _iso(row[0]), "last_day": _iso(row[1]), "refreshed_at": _iso(row[2])}
