"""Outils partagés des analyses avancées : axes d'analyse, fenêtres de temps, formats en français, exécution SQL.

Aucune valeur venant de l'utilisateur n'est collée telle quelle dans le SQL : les axes viennent d'une liste blanche,
les dates et nombres sont convertis en entiers, les libellés sont échappés. Le SQL est exécuté avec le rôle
PostgreSQL en LECTURE SEULE (retailbi_reader), comme le Text-to-SQL.
"""

from __future__ import annotations

import datetime as dt
import decimal
import os
import unicodedata
from dataclasses import dataclass
from typing import Any, Protocol


class SQLExecutor(Protocol):
    async def run(self, sql: str) -> tuple[list[str], list[list[Any]]]: ...


def to_jsonable(value: Any) -> Any:
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, dt.date | dt.datetime):
        return value.isoformat()
    return value


class ReadOnlyExecutor:
    """Exécute une requête avec le rôle en lecture seule (SQLAlchemy 2.0 async + asyncpg)."""

    def __init__(self, max_rows: int = 200_000) -> None:
        self.max_rows = max_rows

    async def run(self, sql: str) -> tuple[list[str], list[list[Any]]]:  # pragma: no cover - base réelle
        from sqlalchemy import text

        from app.db.database import get_reader_sessionmaker

        async with get_reader_sessionmaker()() as session, session.begin():
            await session.execute(text("SET TRANSACTION READ ONLY"))
            result = await session.execute(text(sql))
            columns = list(result.keys())
            rows = [[to_jsonable(v) for v in row] for row in result.fetchmany(self.max_rows)]
        return columns, rows


# --------------------------------------------------------------------------- #
# Axes d'analyse (liste blanche) : nom technique -> libellés en français
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Axis:
    key: str
    expr: str  # expression SQL (alias a = dim_article, s = fact_sales, c = dim_channel)
    singular: str
    plural: str
    keywords: tuple[str, ...]


AXES: dict[str, Axis] = {
    "article": Axis(
        "article",
        "a.prod_name || ' (' || a.article_id || ')'",
        "article",
        "articles",
        ("article", "produit", "reference", "modele"),
    ),
    "couleur": Axis("couleur", "a.colour_group_name", "couleur", "couleurs", ("couleur", "coloris", "teinte")),
    "categorie": Axis(
        "categorie",
        "a.product_type_name",
        "catégorie",
        "catégories",
        ("categorie", "type de produit", "types de produit", "type d'article"),
    ),
    "famille": Axis(
        "famille",
        "a.product_group_name",
        "famille de produits",
        "familles de produits",
        ("famille", "groupe de produit"),
    ),
    "rayon": Axis("rayon", "a.department_name", "rayon", "rayons", ("rayon", "departement")),
    "section": Axis("section", "a.section_name", "section", "sections", ("section",)),
    "univers": Axis("univers", "a.index_group_name", "univers", "univers", ("univers", "femme", "homme", "enfant")),
    "motif": Axis("motif", "a.graphical_appearance_name", "motif", "motifs", ("motif", "imprime")),
    "canal": Axis("canal", "c.channel_label", "canal de vente", "canaux de vente", ("canal", "canaux")),
}


def ascii_lower(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def detect_axis(question: str, default: str = "article") -> Axis:
    q = ascii_lower(question)
    # l'ordre compte : « type de produit » avant « produit », « famille » avant « produit »
    for key in ("couleur", "categorie", "famille", "rayon", "section", "motif", "canal", "univers", "article"):
        if any(word in q for word in AXES[key].keywords):
            return AXES[key]
    return AXES[default]


def sql_literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


# --------------------------------------------------------------------------- #
# Dates et fenêtres de temps
# --------------------------------------------------------------------------- #
DEFAULT_LAST_DATE = dt.date(2020, 9, 22)  # dernière vente du jeu H&M (remplacée par la vraie date lue en base)
MONTHS = (
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
)
DAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


def date_key(day: dt.date) -> int:
    return day.year * 10_000 + day.month * 100 + day.day


def from_key(key: int | str) -> dt.date:
    k = int(key)
    return dt.date(k // 10_000, k // 100 % 100, k % 100)


def fr_date(day: dt.date, weekday: bool = False) -> str:
    text = f"{'1er' if day.day == 1 else day.day} {MONTHS[day.month - 1]} {day.year}"
    return f"{DAYS[day.weekday()]} {text}" if weekday else text


@dataclass(frozen=True)
class Window:
    start: dt.date
    end: dt.date
    label: str

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def start_key(self) -> int:
        return date_key(self.start)

    @property
    def end_key(self) -> int:
        return date_key(self.end)


GRANULARITIES = ("jour", "semaine", "mois", "trimestre", "28j")


def _month_bounds(year: int, month: int) -> tuple[dt.date, dt.date]:
    start = dt.date(year, month, 1)
    nxt = dt.date(year + month // 12, month % 12 + 1, 1)
    return start, nxt - dt.timedelta(days=1)


def compare_windows(granularity: str, last: dt.date) -> tuple[Window, Window]:
    """(période précédente, période récente), toujours des périodes COMPLÈTES jusqu'à `last` inclus.

    jour : dernier jour vs veille ; semaine : dernière semaine complète (lundi-dimanche) vs la précédente ;
    mois : dernier mois complet vs le précédent ; trimestre : dernier trimestre complet vs le précédent ;
    28j : 28 derniers jours vs les 28 d'avant (fenêtre glissante, utile en fin de données).
    """
    if granularity == "jour":
        prev = last - dt.timedelta(days=1)
        return Window(prev, prev, f"le {fr_date(prev, True)}"), Window(last, last, f"le {fr_date(last, True)}")
    if granularity == "semaine":
        end = last if last.weekday() == 6 else last - dt.timedelta(days=last.weekday() + 1)
        start = end - dt.timedelta(days=6)
        p_end, p_start = start - dt.timedelta(days=1), start - dt.timedelta(days=7)
        return (
            Window(p_start, p_end, f"la semaine du {fr_date(p_start)}"),
            Window(start, end, f"la semaine du {fr_date(start)}"),
        )
    if granularity in ("mois", "trimestre"):
        months = 1 if granularity == "mois" else 3
        # dernier mois (ou trimestre) entièrement couvert par les données
        end_month = last.month if _month_bounds(last.year, last.month)[1] == last else last.month - 1
        year = last.year
        if end_month == 0:
            end_month, year = 12, year - 1
        if months == 3:
            end_month -= end_month % 3
            if end_month == 0:
                end_month, year = 12, year - 1
        idx = year * 12 + end_month - 1  # index du dernier mois retenu
        cur_start = _month_bounds((idx - months + 1) // 12, (idx - months + 1) % 12 + 1)[0]
        cur_end = _month_bounds(idx // 12, idx % 12 + 1)[1]
        p_idx = idx - months
        prev_start = _month_bounds((p_idx - months + 1) // 12, (p_idx - months + 1) % 12 + 1)[0]
        prev_end = _month_bounds(p_idx // 12, p_idx % 12 + 1)[1]

        def label(start: dt.date) -> str:
            if months == 1:
                return f"{MONTHS[start.month - 1]} {start.year}"
            return f"le trimestre {(start.month - 1) // 3 + 1} {start.year}"

        return Window(prev_start, prev_end, label(prev_start)), Window(cur_start, cur_end, label(cur_start))
    if granularity == "28j":
        start = last - dt.timedelta(days=27)
        p_end, p_start = start - dt.timedelta(days=1), start - dt.timedelta(days=28)
        return (
            Window(p_start, p_end, f"les 28 jours précédents (du {fr_date(p_start)} au {fr_date(p_end)})"),
            Window(start, last, f"les 28 derniers jours (du {fr_date(start)} au {fr_date(last)})"),
        )
    raise ValueError(f"granularité inconnue : {granularity} (attendu : {', '.join(GRANULARITIES)})")


def detect_granularity(question: str, default: str = "28j") -> str:
    q = ascii_lower(question)
    if any(w in q for w in ("trimestre", "trimestriel")):
        return "trimestre"
    if any(w in q for w in ("d'un mois", "ce mois", "mois dernier", "mensuel", "sur le mois", "par mois", "du mois")):
        return "mois"
    if any(w in q for w in ("semaine", "hebdo")):
        return "semaine"
    if any(w in q for w in ("jour a l'autre", "hier", "aujourd'hui", "quotidien", "d'un jour", "la veille", "du jour")):
        return "jour"
    return default


# --------------------------------------------------------------------------- #
# Nombres en français
# --------------------------------------------------------------------------- #
def fr_number(value: float | int, decimals: int = 0) -> str:
    text = f"{value:,.{decimals}f}".replace(",", " ").replace(".", ",")
    return text.replace(" ", "\u202f")


def fr_units(value: float | int, decimals: int = 0, word: str = "unité") -> str:
    """« 1 unité », « 0,8 unité », « 12 unités » (en français, le pluriel commence à 2)."""
    return f"{fr_number(value, decimals)} {word}{'s' if abs(value) >= 2 else ''}"


def fr_pct(value: float | None, signed: bool = True) -> str:
    if value is None:
        return "nouveau"
    sign = "+" if signed and value > 0 else ("−" if value < 0 else "")
    return f"{sign}{fr_number(abs(value), 0 if abs(value) >= 10 else 1)} %"


def env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default
