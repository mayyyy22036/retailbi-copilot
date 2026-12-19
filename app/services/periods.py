"""Compréhension des périodes et des « top N » dans la question (fonctions pures, sans LLM).

Pourquoi : les données H&M s'arrêtent le 2020-09-22. Pour le LLM, « ce mois-ci » veut dire le mois réel
(décembre 2026) : il répondait AUCUNE_REQUETE ou filtrait sur une période vide. Ici, « aujourd'hui » = la
dernière date de vente de la base, et la période est traduite en bornes date_key exactes, données au LLM.

    resolve_period("Quelles catégories rapportent le plus ce mois-ci ?", DataCalendar.default())
    -> Period(label="septembre 2020 (mois en cours, partiel : du 1er au 22)", start=2020-09-01, end=2020-09-22)
"""

from __future__ import annotations

import datetime as dt
import os
import re
import unicodedata
from dataclasses import dataclass

DEFAULT_FIRST_DATE = dt.date(2018, 9, 20)
DEFAULT_LAST_DATE = dt.date(2020, 9, 22)
DEFAULT_TOP_N = 10  # « les catégories qui rapportent le plus » sans nombre -> top 10

MONTHS_FR = [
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
]
_MONTHS_ASCII = {
    "janvier": 1,
    "fevrier": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "aout": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "decembre": 12,
}
_NUMBERS_FR = {
    "un": 1,
    "une": 1,
    "deux": 2,
    "trois": 3,
    "quatre": 4,
    "cinq": 5,
    "six": 6,
    "sept": 7,
    "huit": 8,
    "neuf": 9,
    "dix": 10,
    "douze": 12,
    "quinze": 15,
    "vingt": 20,
}


def _ascii(text: str) -> str:
    """Minuscules sans accents ni apostrophes typographiques : « Août » -> « aout »."""
    text = unicodedata.normalize("NFKD", text.replace("’", "'")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text.lower())


def _number(token: str) -> int | None:
    return int(token) if token.isdigit() else _NUMBERS_FR.get(token)


def _fr(day: dt.date) -> str:
    return day.strftime("%d/%m/%Y")


def _month_end(year: int, month: int) -> dt.date:
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    return nxt - dt.timedelta(days=1)


def _add_months(day: dt.date, months: int) -> dt.date:
    index = day.year * 12 + day.month - 1 + months
    return dt.date(index // 12, index % 12 + 1, 1)


@dataclass(frozen=True)
class DataCalendar:
    """Première et dernière date de vente présentes dans fact_sales."""

    first: dt.date
    last: dt.date

    @classmethod
    def default(cls) -> DataCalendar:
        """Valeurs du chargement complet (H&M 2018-09-20 -> 2020-09-22), modifiables par le .env."""
        first = os.getenv("DATA_FIRST_DATE")
        last = os.getenv("DATA_LAST_DATE")
        return cls(
            dt.date.fromisoformat(first) if first else DEFAULT_FIRST_DATE,
            dt.date.fromisoformat(last) if last else DEFAULT_LAST_DATE,
        )

    @classmethod
    def from_date_keys(cls, first_key: int, last_key: int) -> DataCalendar:
        def to_date(key: int) -> dt.date:
            key = int(key)
            return dt.date(key // 10000, key // 100 % 100, key % 100)

        return cls(to_date(first_key), to_date(last_key))

    def prompt_line(self) -> str:
        return (
            f"Les données couvrent du {self.first.isoformat()} au {self.last.isoformat()}. « Aujourd'hui », "
            f"« ce mois-ci », « cette semaine », « récemment » se comprennent par rapport au "
            f"{self.last.isoformat()} (dernière date de vente), jamais par rapport à la date réelle."
        )


@dataclass(frozen=True)
class Period:
    label: str  # texte pour le LLM et la réponse : « septembre 2020 (partiel : du 1er au 22) »
    start: dt.date
    end: dt.date
    outside: bool = False  # aucune donnée sur cette période

    @property
    def start_key(self) -> int:
        return int(self.start.strftime("%Y%m%d"))

    @property
    def end_key(self) -> int:
        return int(self.end.strftime("%Y%m%d"))

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def short(self) -> str:
        """Nom court pour un libellé SQL : « dernier mois disponible : septembre 2020 (partiel...) » -> « septembre 2020 »."""
        return self.label.split(" (")[0].split(" : ")[-1]

    def sql_hint(self) -> str:
        return (
            f"Période demandée : {self.label}. Filtre à utiliser : date_key BETWEEN {self.start_key} AND "
            f"{self.end_key} (du {self.start.isoformat()} au {self.end.isoformat()})."
        )


def _clip(label: str, start: dt.date, end: dt.date, cal: DataCalendar) -> Period:
    """Coupe la période aux dates disponibles et signale un mois ou une semaine incomplets."""
    if end < cal.first or start > cal.last:
        return Period(label, start, end, outside=True)
    real_start, real_end = max(start, cal.first), min(end, cal.last)
    if (real_start, real_end) != (start, end):
        label += f" (partiel : données du {_fr(real_start)} au {_fr(real_end)})"
    return Period(label, real_start, real_end)


def _month_period(year: int, month: int, cal: DataCalendar, prefix: str = "") -> Period:
    label = f"{prefix}{MONTHS_FR[month - 1]} {year}"
    return _clip(label, dt.date(year, month, 1), _month_end(year, month), cal)


def resolve_period(question: str, cal: DataCalendar) -> Period | None:
    """Période explicite ou relative de la question ; None si la question n'en contient pas."""
    q = _ascii(question)
    last = cal.last

    # 1. Mois nommé avec année : « septembre 2020 », « en août 2019 »
    m = re.search(r"\b(" + "|".join(_MONTHS_ASCII) + r")\s+(20\d\d)\b", q)
    if m:
        return _month_period(int(m.group(2)), _MONTHS_ASCII[m.group(1)], cal)

    # 2. Les N derniers jours / semaines / mois
    m = re.search(
        r"\b(?:les|ces|sur les|depuis les)?\s*(\d+|"
        + "|".join(_NUMBERS_FR)
        + r")\s+(derniers|dernieres)\s+(jours|semaines|mois)\b",
        q,
    )
    if m and _number(m.group(1)):
        n, unit = _number(m.group(1)) or 1, m.group(3)
        if unit == "jours":
            start = last - dt.timedelta(days=n - 1)
        elif unit == "semaines":
            start = last - dt.timedelta(days=last.weekday()) - dt.timedelta(weeks=n - 1)
        else:
            start = _add_months(last, -(n - 1))
        word = "dernières" if unit == "semaines" else "derniers"
        return _clip(f"les {n} {word} {unit} disponibles", start, last, cal)

    # 3. Mois relatifs
    if re.search(r"\b(le )?mois (dernier|precedent)\b", q):
        prev = _add_months(last, -1)
        return _month_period(prev.year, prev.month, cal, "mois précédent : ")
    if re.search(
        r"\bce mois(-ci| ci)?\b|\bmois (en cours|courant|actuel)\b|\bdernier mois\b|"
        r"\bmois le plus recent\b",
        q,
    ):
        return _month_period(last.year, last.month, cal, "dernier mois disponible : ")

    # 4. Semaines relatives (semaine ISO, du lundi au dimanche)
    monday = last - dt.timedelta(days=last.weekday())
    if re.search(r"\b(la )?semaine (derniere|precedente)\b", q):
        start = monday - dt.timedelta(weeks=1)
        return _clip("semaine précédente", start, start + dt.timedelta(days=6), cal)
    if re.search(r"\bcette semaine\b|\bsemaine (en cours|courante)\b|\bderniere semaine\b", q):
        return _clip("dernière semaine disponible", monday, monday + dt.timedelta(days=6), cal)

    # 5. Trimestres et années relatifs
    q_start = dt.date(last.year, 3 * ((last.month - 1) // 3) + 1, 1)
    if re.search(r"\b(le )?trimestre (dernier|precedent)\b", q):
        start = _add_months(q_start, -3)
        return _clip("trimestre précédent", start, q_start - dt.timedelta(days=1), cal)
    if re.search(r"\bce trimestre\b|\btrimestre (en cours|courant)\b|\bdernier trimestre\b", q):
        return _clip("dernier trimestre disponible", q_start, _month_end(q_start.year, q_start.month + 2), cal)
    if re.search(r"\b(l'|l )?annee (derniere|precedente)\b", q):
        return _clip(f"année {last.year - 1}", dt.date(last.year - 1, 1, 1), dt.date(last.year - 1, 12, 31), cal)
    if re.search(r"\bcette annee\b|\bannee en cours\b", q):
        return _clip(f"année {last.year}", dt.date(last.year, 1, 1), dt.date(last.year, 12, 31), cal)

    # 6. Jours relatifs
    if re.search(r"\baujourd'?hui\b|\bdernier jour\b", q):
        return _clip(f"dernier jour disponible ({_fr(last)})", last, last, cal)
    if re.search(r"\bhier\b", q):
        day = last - dt.timedelta(days=1)
        return _clip(f"veille du dernier jour disponible ({_fr(day)})", day, day, cal)

    # 7. Année seule, hors de la période : « en 2021 », « en 2017 »
    m = re.search(r"\b(?:en|pour|sur|de l'annee)\s+(20\d\d)\b", q)
    if m:
        year = int(m.group(1))
        if year < cal.first.year or year > cal.last.year:
            return Period(f"année {year}", dt.date(year, 1, 1), dt.date(year, 12, 31), outside=True)
    return None


# --------------------------------------------------------------------------- #
# Comparaison de deux périodes
# --------------------------------------------------------------------------- #
_COMPARE_RE = re.compile(
    r"compar|par rapport|\bvs\b|versus|\bcontre\b|\bentre\b.+\bet\b|evolution|evolue|"
    r"progress|recul|baisse|hausse|difference|ecart"
)
_MONTH_RE = re.compile(r"\b(" + "|".join(_MONTHS_ASCII) + r")\s+(20\d\d)\b")
_YEAR_RE = re.compile(r"\b(20[12]\d)\b")


def previous_period(period: Period, cal: DataCalendar) -> Period | None:
    """Période précédente de même nature : mois -> mois d'avant, sinon même nombre de jours juste avant."""
    if period.start.day == 1 and period.end >= period.start and (period.short.split(" ")[0] in MONTHS_FR):
        prev = _add_months(period.start, -1)
        result = _month_period(prev.year, prev.month, cal)
    else:
        end = period.start - dt.timedelta(days=1)
        result = _clip(f"{period.days} jours précédents", end - dt.timedelta(days=period.days - 1), end, cal)
    return None if result.outside else result


def resolve_comparison(question: str, cal: DataCalendar) -> tuple[Period, Period] | None:
    """Deux périodes à comparer (la plus ancienne d'abord) ; None si la question n'en compare pas deux.

    « comparer les ventes entre septembre 2020 et août 2020 » -> (août 2020, septembre 2020 partiel)
    « ce mois-ci par rapport au mois dernier » -> (août 2020, septembre 2020)
    « 2019 vs 2020 » -> (année 2019, année 2020 partielle)
    """
    q = _ascii(question)
    cue = bool(_COMPARE_RE.search(q))
    found: list[Period] = []

    def add(period: Period | None) -> None:
        if period is not None and not period.outside and all(p.start != period.start for p in found):
            found.append(period)

    if not cue:
        # « de septembre 2018 à septembre 2020 » est UNE période (plage), pas une comparaison
        return None
    for m in _MONTH_RE.finditer(q):
        add(_month_period(int(m.group(2)), _MONTHS_ASCII[m.group(1)], cal))
    if len(found) < 2:
        if re.search(r"\bce mois(-ci| ci)?\b|\bmois (en cours|courant|actuel)\b|\bdernier mois\b", q):
            add(_month_period(cal.last.year, cal.last.month, cal))
        if re.search(r"\bmois (dernier|precedent|d'avant)\b", q):
            prev = _add_months(cal.last, -1)
            add(_month_period(prev.year, prev.month, cal))
        if not _MONTH_RE.search(q):
            for m in _YEAR_RE.finditer(q):
                year = int(m.group(1))
                add(_clip(f"année {year}", dt.date(year, 1, 1), dt.date(year, 12, 31), cal))
        if len(found) == 1 and re.search(r"precedent|d'avant|mois dernier|par rapport", q):
            add(previous_period(found[0], cal))
        if not found:
            single = resolve_period(question, cal)
            if single is not None and not single.outside and re.search(r"precedent|d'avant|par rapport", q):
                add(single)
                add(previous_period(single, cal))
    if len(found) < 2:
        return None
    first, second = sorted(found[:2], key=lambda p: p.start)
    return first, second


def comparison_hint(p1: Period, p2: Period) -> str:
    case = f"CASE WHEN f.date_key BETWEEN {p1.start_key} AND {p1.end_key} THEN 'P1 {p1.short}' ELSE 'P2 {p2.short}' END"
    return (
        "Comparaison demandée entre deux périodes :\n"
        f"- P1 = {p1.label} : date_key BETWEEN {p1.start_key} AND {p1.end_key} ({p1.days} jours)\n"
        f"- P2 = {p2.label} : date_key BETWEEN {p2.start_key} AND {p2.end_key} ({p2.days} jours)\n"
        f"Renvoie UNE LIGNE PAR PÉRIODE avec la colonne periode = {case}, les mesures demandées "
        "(units = count(*), ca = round(sum(f.price), 2) si le CA est demandé) et nb_jours = count(DISTINCT f.date_key) ; "
        f"WHERE f.date_key BETWEEN {p1.start_key} AND {p1.end_key} OR f.date_key BETWEEN {p2.start_key} AND "
        f"{p2.end_key} ; GROUP BY 1 ORDER BY 1. Pas de part en %. "
        "Si un détail par segment est demandé (par catégorie, par canal...), renvoie plutôt une ligne par segment "
        "avec les colonnes <mesure>_p1 et <mesure>_p2 (count(*) FILTER (WHERE ...)), triées par écart absolu."
    )


# --------------------------------------------------------------------------- #
# « Top N » : nombre de lignes demandé
# --------------------------------------------------------------------------- #
_SERIES_RE = re.compile(
    r"\bpar (jour|semaine|mois|an|annee|trimestre|saison)\b|\bchaque\b|\bevolution\b|"
    r"\bdans le temps\b|\bpar (couleur|canal|categorie|tranche)s? et\b"
)
_RANKING_RE = re.compile(
    r"\ble(s)? plus\b|\ble(s)? moins\b|\bmeilleur|\bpire|\btop\b|\bclassement\b|"
    r"\brapporte(nt)? le plus\b|\bprincipa(les|ux)\b"
)
_NUM = r"(\d+|" + "|".join(_NUMBERS_FR) + r")"


def requested_top_n(question: str) -> int | None:
    """Nombre de lignes voulu par une question de classement ; None si ce n'est pas un classement simple.

    « Top 5 des catégories » -> 5 ; « les 3 couleurs les plus vendues » -> 3 ;
    « Quelles catégories rapportent le plus ? » -> 10 (DEFAULT_TOP_N) ;
    « Quel jour vend le plus ? » -> 1 ; « Top 5 des catégories par mois » -> None (une série, pas un top).
    """
    q = _ascii(question)
    if _SERIES_RE.search(q):
        return None
    for pattern in (
        r"\btop\s*-?\s*" + _NUM + r"\b",
        r"\b" + _NUM + r"\s+(?:premiers|premieres|meilleurs|meilleures|pires|plus|moins)\b",
        r"\b(?:les|des|aux)\s+"
        + _NUM
        + r"\s+(?!derni|premi|jours|semaines|mois|ans|annees)[a-z'\-]+(?:\s+[a-z'\-()_]+){0,6}?\s+(?:les\s+)?"
        r"(?:plus|moins)\b",
    ):
        m = re.search(pattern, q)
        if m:
            n = _number(m.group(1))
            if n and n <= 100:
                return n
    if not _RANKING_RE.search(q):
        return None
    if re.search(r"^\s*(quel|quelle)\s|\bqui (a|vend|rapporte)\b.*\ble plus\b", q) and not re.search(
        r"\b(quels|quelles)\b", q
    ):
        return 1
    return DEFAULT_TOP_N


# --------------------------------------------------------------------------- #
# Périodes explicites : plages, jours, années, trimestres, « depuis »
# --------------------------------------------------------------------------- #
_MONTH_NAMES = "|".join(_MONTHS_ASCII)
_DATE_TOKEN = (
    r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|\d{1,2}(?:er)? (?:" + _MONTH_NAMES + r") \d{4}|"
    r"(?:" + _MONTH_NAMES + r")(?: \d{4})?|\d{4})"
)
_RANGE_RE = re.compile(
    r"\b(?:du|de|depuis|entre)\s+(?:le\s+)?"
    + _DATE_TOKEN
    + r"\s+(?:au|a|jusqu'au|jusqu'a|et)\s+(?:le\s+)?"
    + _DATE_TOKEN
    + r"\b"
)
_STRONG_COMPARE_RE = re.compile(r"compar|par rapport|\bvs\b|versus|\bcontre\b|difference|ecart")
_FULL_RE = re.compile(
    r"toute la periode|sur toute|depuis le debut|tout l'historique|au total|sur l'ensemble|"
    r"de septembre 2018 a septembre 2020|depuis toujours|tout le temps"
)


def _parse_token(
    token: str, cal: DataCalendar, *, default_year: int | None = None
) -> tuple[dt.date, dt.date, str] | None:
    """Une borne : jour exact, mois (avec ou sans année), ou année -> (début, fin, libellé)."""
    token = token.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", token):
            day = dt.date.fromisoformat(token)
            return day, day, _fr(day)
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", token)
        if m:
            day = dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            return day, day, _fr(day)
        m = re.fullmatch(r"(\d{1,2})(?:er)? (" + _MONTH_NAMES + r") (\d{4})", token)
        if m:
            day = dt.date(int(m.group(3)), _MONTHS_ASCII[m.group(2)], int(m.group(1)))
            return day, day, _fr(day)
    except ValueError:
        return None
    m = re.fullmatch(r"(" + _MONTH_NAMES + r")(?: (\d{4}))?", token)
    if m:
        year = int(m.group(2)) if m.group(2) else default_year
        if year is None:
            return None
        month = _MONTHS_ASCII[m.group(1)]
        return dt.date(year, month, 1), _month_end(year, month), f"{MONTHS_FR[month - 1]} {year}"
    if re.fullmatch(r"(19|20)\d\d", token):
        year = int(token)
        return dt.date(year, 1, 1), dt.date(year, 12, 31), str(year)
    return None


def resolve_range(question: str, cal: DataCalendar) -> Period | None:
    """« de septembre 2018 à septembre 2020 », « du 01/03/2020 au 15/03/2020 », « entre janvier et mars 2020 »."""
    q = _ascii(question)
    m = _RANGE_RE.search(q)
    if not m:
        return None
    end = _parse_token(m.group(2), cal)
    if end is None:
        return None
    start = _parse_token(m.group(1), cal, default_year=end[0].year)
    if start is None or start[0] > end[1]:
        return None
    return _clip(f"du {_fr(start[0])} au {_fr(end[1])}", start[0], end[1], cal)


def range_endpoints(question: str, cal: DataCalendar) -> tuple[Period, Period] | None:
    """Les deux bornes d'une plage, pour « compare septembre 2018 à septembre 2020 »."""
    q = _ascii(question)
    m = _RANGE_RE.search(q)
    if not m:
        return None
    end = _parse_token(m.group(2), cal)
    start = _parse_token(m.group(1), cal, default_year=end[0].year) if end else None
    if not start or not end:
        return None
    p1, p2 = _clip(start[2], start[0], start[1], cal), _clip(end[2], end[0], end[1], cal)
    if p1.outside or p2.outside:
        return None
    return p1, p2


_QUARTER_RE = re.compile(
    r"\b(?:t([1-4])|([1-4])(?:e|er|eme)? trimestre|(premier|deuxieme|second|troisieme|quatrieme) trimestre)"
    r"\s+(?:de |de l'annee )?(20\d\d)\b"
)
_ORDINALS = {"premier": 1, "deuxieme": 2, "second": 2, "troisieme": 3, "quatrieme": 4}
_SEASON_YEAR_RE = re.compile(r"\b(hiver|printemps|ete|automne)\s+(20\d\d)\b")


def resolve_explicit(question: str, cal: DataCalendar) -> Period | None:
    """Jour précis, trimestre, année, « depuis ... » ; None sinon (voir aussi resolve_period)."""
    q = _ascii(question)
    m = re.search(r"\bdepuis (?:le )?" + _DATE_TOKEN + r"\b", q)
    if m and not _RANGE_RE.search(q):
        start = _parse_token(m.group(1), cal)
        if start:
            return _clip(f"depuis le {_fr(max(start[0], cal.first))}", start[0], cal.last, cal)
    m = _QUARTER_RE.search(q)
    if m:
        number = int(m.group(1) or m.group(2) or _ORDINALS[m.group(3)])
        year = int(m.group(4))
        first_day = dt.date(year, 3 * number - 2, 1)
        return _clip(f"T{number} {year}", first_day, _month_end(year, 3 * number), cal)
    m = re.search(
        r"\b(?:le |du |au |pour le |journee du )(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|\d{1,2}(?:er)? (?:"
        + _MONTH_NAMES
        + r") \d{4})\b",
        q,
    )
    if m:
        day = _parse_token(m.group(1), cal)
        if day:
            return _clip(f"le {day[2]}", day[0], day[1], cal)
    m = re.search(r"\b(?:en|pour|sur|de l'annee|l'annee|annee|durant|pendant)\s+(20\d\d)\b", q) or re.search(
        r"^\s*(20\d\d)\b|\b(20\d\d)\s*\??\s*$", q
    )
    if m and not _MONTH_RE.search(q):
        year = int(next(g for g in m.groups() if g))
        return _clip(f"année {year}", dt.date(year, 1, 1), dt.date(year, 12, 31), cal)
    return None


def is_full_period(question: str) -> bool:
    return bool(_FULL_RE.search(_ascii(question)))


def find_period(question: str, cal: DataCalendar) -> Period | None:
    """Plage, puis période explicite, puis période relative (« ce mois-ci »)."""
    return resolve_range(question, cal) or resolve_explicit(question, cal) or resolve_period(question, cal)
