"""Moteur d'analyse BI : la question devient un PLAN (mesure x axe x granularité x période x type d'analyse),
puis une requête SQL écrite par le code (pas par le LLM), puis des faits calculés en Python.

Pourquoi : le LLM écrivait une requête différente à chaque relance (unités -> CA sans le dire), oubliait
d'agréger (150 lignes triées par date, d'où « seules les données de 2018 »), ou partait en documentation
(« d'un mois à l'autre »). Le plan rend ces cas déterministes, testables et rapides (aucun appel LLM pour le SQL).
Une question que le plan ne sait pas lire (stock, définition, marge...) repart sur le chemin LLM habituel.

    plan = plan_question("Comment évoluent les 5 couleurs les plus vendues d'un mois à l'autre ?", CAL)
    plan.kind == "series", plan.grain == "month", plan.dimension == "colour", plan.top_n == 5
    render_sql(plan, CAL)  -> WITH top_seg AS (...) SELECT ... GROUP BY ... LIMIT 5000

Types d'analyse : total, ranking (classement / répartition, part du total), series (évolution par jour,
semaine, mois, trimestre ou année, avec variation d'une période à l'autre), comparison (deux périodes,
globale ou par segment), growth (segments en hausse / en baisse), share_of (« quelle part ... le week-end »).
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from app.services.periods import (
    DataCalendar,
    Period,
    _clip,
    _month_end,
    find_period,
    is_full_period,
    previous_period,
    range_endpoints,
    resolve_comparison,
    resolve_range,
)

SERIES_MAX_ROWS = 5000  # série par jour sur 2 ans x 6 segments = 4 404 lignes
DEFAULT_SEGMENTS = 5  # nombre de segments suivis dans une évolution par axe
DEFAULT_RANKING = 10
DISTRIBUTION_ROWS = 15
GROWTH_WINDOW_DAYS = 28
GROWTH_MIN_UNITS = 30


def _ascii(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("’", "'")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text.lower()).strip()


def fmt(value: Any, pct: bool = False) -> str:
    """Nombre à la française : 544000 -> « 544 000 » ; 34.71 -> « 34,7 » ; 0.0281 -> « 0,0281 »."""
    number = float(value)
    if pct:
        text = f"{number:,.1f}"
    elif isinstance(value, int) or number.is_integer() or abs(number) >= 100:
        text = f"{number:,.0f}"
    elif abs(number) >= 1:
        text = f"{number:,.1f}"
    elif number == 0:
        text = "0"
    else:
        text = f"{number:.3g}"
    return text.replace(",", " ").replace(".", ",")


# --------------------------------------------------------------------------- #
# Catalogue : mesures, axes, granularités
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Measure:
    key: str  # alias SQL
    label: str  # « articles vendus »
    template: str  # expression avec {flt} pour un FILTER (WHERE ...) éventuel
    additive: bool  # une part du total a un sens
    round_to: int | None = None
    unit: str = ""  # après un nombre : « 544 000 articles vendus », « 199 de chiffre d'affaires »
    subject: str = ""  # sujet d'une phrase : « le chiffre d'affaires passe de ... »
    of: str = ""  # « 30 % du chiffre d'affaires »

    def sql(self, flt: str = "") -> str:
        raw = self.template.format(flt=flt)
        return f"round({raw}, {self.round_to})" if self.round_to is not None else raw

    def raw(self, flt: str = "") -> str:
        return self.template.format(flt=flt)


_BASKET = "count(DISTINCT (f.customer_key, f.date_key)){flt}"
MEASURES: dict[str, Measure] = {
    "units": Measure(
        "units",
        "articles vendus",
        "count(*){flt}",
        True,
        None,
        "articles vendus",
        "le nombre d'articles vendus",
        "des articles vendus",
    ),
    "ca": Measure(
        "ca",
        "chiffre d'affaires",
        "sum(f.price){flt}",
        True,
        2,
        "de chiffre d'affaires",
        "le chiffre d'affaires",
        "du chiffre d'affaires",
    ),
    "clients": Measure(
        "clients",
        "clients différents",
        "count(DISTINCT f.customer_key){flt}",
        False,
        None,
        "clients différents",
        "le nombre de clients différents",
        "des clients",
    ),
    "paniers": Measure("paniers", "paniers", _BASKET, False, None, "paniers", "le nombre de paniers", "des paniers"),
    "panier_moyen": Measure(
        "panier_moyen",
        "panier moyen",
        "sum(f.price){flt} / NULLIF(" + _BASKET + ", 0)",
        False,
        4,
        "de panier moyen",
        "le panier moyen",
        "du panier moyen",
    ),
    "articles_par_panier": Measure(
        "articles_par_panier",
        "articles par panier",
        "count(*){flt}::numeric / NULLIF(" + _BASKET + ", 0)",
        False,
        2,
        "articles par panier",
        "le nombre d'articles par panier",
        "des articles par panier",
    ),
    "prix_moyen": Measure(
        "prix_moyen",
        "prix moyen d'un article",
        "avg(f.price){flt}",
        False,
        4,
        "de prix moyen",
        "le prix moyen d'un article",
        "du prix moyen",
    ),
    "references": Measure(
        "references",
        "références différentes vendues",
        "count(DISTINCT f.article_id){flt}",
        False,
        None,
        "références différentes",
        "le nombre de références vendues",
        "des références",
    ),
}
BASKET_NOTE = "Un panier = les achats d'un même client sur une même journée (il n'y a pas de numéro de commande)."

_MEASURE_PATTERNS: list[tuple[str, str]] = [
    ("panier_moyen", r"panier moyen|valeur moyenne d.(un|du) panier|montant moyen (d.un|du|par) (panier|achat)"),
    ("articles_par_panier", r"articles? par panier|taille (moyenne )?(du|des|d.un) panier"),
    (
        "paniers",
        r"(nombre|combien) de (paniers|commandes|transactions|achats|tickets|passages)|\bpaniers\b|\ben paniers\b",
    ),
    ("prix_moyen", r"prix moyen|prix unitaire moyen|indice de prix moyen"),
    (
        "clients",
        r"(nombre|combien|nb) de clients|clients? (distincts|differents|uniques|actifs)|\bacheteu|\ben clients\b|"
        r"combien de personnes",
    ),
    ("references", r"(articles|references|produits) (differents|distincts|uniques)|nombre de references"),
    (
        "ca",
        r"chiffre d.affaires|\bca\b|indice de ca|revenu|recette|(?<!par )\brapport(e|ent|ait|aient|é)?\b|"
        r"en valeur|montant|\beuros?\b|somme des prix|\bgagn",
    ),
    (
        "units",
        r"\bunite|articles vendus|nombre d.articles|combien d.articles|\bvolume|quantite|\bpieces|en nombre|"
        r"\bvendu|\bvend\b|se vendent|vendent|\bventes?\b",
    ),
]


@dataclass(frozen=True)
class Dimension:
    key: str  # alias SQL
    label: str  # « couleur »
    plural: str  # « couleurs »
    select: str
    group: str
    join: str = ""  # a (article), d (date), cu (client), ch (canal)
    natural_order: str | None = None  # ordre naturel (jours de la semaine, tranches d'âge...)
    small: bool = False  # peu de valeurs : on les montre toutes


DIMENSIONS: dict[str, Dimension] = {
    "colour": Dimension("colour_group_name", "couleur", "couleurs", "a.colour_group_name", "a.colour_group_name", "a"),
    "colour_master": Dimension(
        "perceived_colour_master_name",
        "couleur principale",
        "couleurs principales",
        "a.perceived_colour_master_name",
        "a.perceived_colour_master_name",
        "a",
    ),
    "colour_value": Dimension(
        "perceived_colour_value_name",
        "ton",
        "tons",
        "a.perceived_colour_value_name",
        "a.perceived_colour_value_name",
        "a",
        small=True,
    ),
    "pattern": Dimension(
        "graphical_appearance_name",
        "motif",
        "motifs",
        "a.graphical_appearance_name",
        "a.graphical_appearance_name",
        "a",
    ),
    "product_type": Dimension(
        "product_type_name", "type de produit", "types de produits", "a.product_type_name", "a.product_type_name", "a"
    ),
    "product_group": Dimension(
        "product_group_name",
        "groupe de produits",
        "groupes de produits",
        "a.product_group_name",
        "a.product_group_name",
        "a",
    ),
    "garment": Dimension(
        "garment_group_name",
        "famille de vêtements",
        "familles de vêtements",
        "a.garment_group_name",
        "a.garment_group_name",
        "a",
    ),
    "department": Dimension(
        "department_name", "département", "départements", "a.department_name", "a.department_name", "a"
    ),
    "index_group": Dimension(
        "index_group_name", "rayon", "rayons", "a.index_group_name", "a.index_group_name", "a", small=True
    ),
    "index": Dimension(
        "index_name", "ligne de produits", "lignes de produits", "a.index_name", "a.index_name", "a", small=True
    ),
    "section": Dimension("section_name", "section", "sections", "a.section_name", "a.section_name", "a"),
    "product": Dimension("prod_name", "produit", "produits", "a.prod_name", "a.prod_name", "a"),
    "age": Dimension(
        "age_band", "tranche d'âge", "tranches d'âge", "cu.age_band", "cu.age_band", "cu", "cu.age_band", True
    ),
    "club": Dimension(
        "club_member_status",
        "statut de fidélité",
        "statuts de fidélité",
        "cu.club_member_status",
        "cu.club_member_status",
        "cu",
        small=True,
    ),
    "newsletter": Dimension(
        "fashion_news_frequency",
        "abonnement newsletter",
        "abonnements newsletter",
        "cu.fashion_news_frequency",
        "cu.fashion_news_frequency",
        "cu",
        small=True,
    ),
    "channel": Dimension(
        "channel_label", "canal", "canaux", "ch.channel_label", "ch.channel_label", "ch", "ch.channel_label", True
    ),
    "weekday": Dimension(
        "day_name",
        "jour de la semaine",
        "jours de la semaine",
        "d.day_name",
        "d.day_of_week, d.day_name",
        "d",
        "d.day_of_week",
        True,
    ),
    "weekend": Dimension(
        "moment",
        "moment de la semaine",
        "moments de la semaine",
        "CASE WHEN d.is_weekend THEN 'Week-end' ELSE 'Semaine' END",
        "d.is_weekend",
        "d",
        "d.is_weekend",
        True,
    ),
    "season": Dimension("season", "saison", "saisons", "d.season", "d.season", "d", small=True),
}

_DIMENSION_PATTERNS: list[tuple[str, str]] = [
    ("weekday", r"jours? de (la )?semaine|quel jour de la semaine"),
    ("weekend", r"week-?end (ou|vs|et|contre) (en )?semaine|semaine (ou|vs|et|contre) (le )?week-?end"),
    ("colour_master", r"couleurs? principales?|famille de couleurs?|perceived_colour_master"),
    ("colour_value", r"\btons?\b|clair ou fonce|valeurs? (percue|de couleur)|perceived_colour_value"),
    ("colour", r"\bcouleurs?\b|\bteintes?\b|\bcoloris\b|colour_group"),
    ("pattern", r"\bmotifs?\b|\bimprimes?\b|graphical_appearance"),
    ("product_group", r"groupes? de produits?|product_group"),
    ("index_group", r"groupes? d.index|\brayons?\b|\bunivers\b|index_group"),
    ("index", r"\bindex\b|index_name|lignes? de produits?"),
    ("garment", r"familles?( de vetements?)?\b|garment"),
    ("department", r"departements?|department"),
    ("section", r"\bsections?\b"),
    ("product_type", r"categories?|types? de produits?|types? d.articles?|product_type"),
    (
        "product",
        r"\bproduits?\b|noms? de produits?|\bmodeles?\b|prod_name|best-?sellers?|quels articles|articles les plus",
    ),
    ("age", r"\bages?\b|tranches? d.age|generations?|age_band"),
    ("club", r"statuts?|\bclub\b|fidelite|club_member"),
    ("newsletter", r"newsletter|fashion.news|abonnement"),
    ("channel", r"\bcana(l|ux)\b(?!\s*[12]\b)|channel"),
    ("season", r"\bsaisons?\b"),
]


@dataclass(frozen=True)
class Grain:
    key: str
    label: str  # « mois »
    adverb: str  # « d'un mois à l'autre »
    select: str
    group: str


GRAINS: dict[str, Grain] = {
    "day": Grain("jour", "jour", "d'un jour à l'autre", "d.full_date", "d.full_date"),
    "week": Grain("semaine", "semaine", "d'une semaine à l'autre", "d.week_start_date", "d.week_start_date"),
    "month": Grain(
        "mois", "mois", "d'un mois à l'autre", "to_char(make_date(d.year, d.month, 1), 'YYYY-MM')", "d.year, d.month"
    ),
    "quarter": Grain(
        "trimestre", "trimestre", "d'un trimestre à l'autre", "d.year || '-T' || d.quarter", "d.year, d.quarter"
    ),
    "year": Grain("annee", "année", "d'une année à l'autre", "d.year", "d.year"),
}
_GRAIN_PATTERNS: list[tuple[str, str]] = [
    (
        "day",
        r"par jour\b(?! de la semaine)|chaque jour|quotidien|journali|jour (apres|par) jour|d.un jour (a|sur) l.?autre|au jour le jour",
    ),
    ("week", r"par semaine|chaque semaine|hebdo|semaine (apres|par) semaine|d.une semaine (a|sur) l.?autre"),
    ("month", r"par mois|chaque mois|mensuel|mois (apres|par) mois|d.un mois (a|sur) l.?autre|mois par mois"),
    ("quarter", r"par trimestre|chaque trimestre|trimestriel|d.un trimestre (a|sur) l.?autre"),
    (
        "year",
        r"par an\b|par annee|chaque annee|annuel|d.une annee (a|sur) l.?autre|d.un an (a|sur) l.?autre|annee (apres|par) annee",
    ),
]
_TIME_RANKING: list[tuple[str, str]] = [
    (
        "day",
        r"\bles (\d+|dix|cinq|trois) jours (ou|qui|avec|ayant|les plus)|"
        r"\bquels? jours?\b(?! de la semaine)|\bquelles? dates?\b|\bjours? record|meilleurs? jours?\b(?! de la semaine)",
    ),
    ("week", r"\bquelles? semaines?\b|meilleures? semaines?"),
    ("month", r"\bquels? mois\b|meilleurs? mois"),
    ("quarter", r"\bquels? trimestres?\b"),
    ("year", r"\bquelles? annees?\b"),
]

# --------------------------------------------------------------------------- #
# Filtres (valeurs) : synonymes français + valeurs exactes du catalogue
# --------------------------------------------------------------------------- #
FR_SYNONYMS: dict[str, tuple[str, str]] = {
    # couleurs
    "noir": ("colour", "Black"),
    "noirs": ("colour", "Black"),
    "noire": ("colour", "Black"),
    "noires": ("colour", "Black"),
    "blanc casse": ("colour", "Off White"),
    "blanc": ("colour", "White"),
    "blancs": ("colour", "White"),
    "blanche": ("colour", "White"),
    "blanches": ("colour", "White"),
    "bleu fonce": ("colour", "Dark Blue"),
    "bleu marine": ("colour", "Dark Blue"),
    "bleu clair": ("colour", "Light Blue"),
    "bleu": ("colour", "Blue"),
    "bleus": ("colour", "Blue"),
    "bleue": ("colour", "Blue"),
    "gris fonce": ("colour", "Dark Grey"),
    "gris clair": ("colour", "Light Grey"),
    "gris": ("colour", "Grey"),
    "beige clair": ("colour", "Light Beige"),
    "beige fonce": ("colour", "Dark Beige"),
    "beige": ("colour", "Beige"),
    "rose clair": ("colour", "Light Pink"),
    "rose": ("colour", "Pink"),
    "roses": ("colour", "Pink"),
    "rouge fonce": ("colour", "Dark Red"),
    "rouge": ("colour", "Red"),
    "rouges": ("colour", "Red"),
    "vert fonce": ("colour", "Dark Green"),
    "vert": ("colour", "Green"),
    "verts": ("colour", "Green"),
    "kaki": ("colour", "Greenish Khaki"),
    "jaune": ("colour", "Yellow"),
    "orange": ("colour", "Orange"),
    "violet": ("colour", "Purple"),
    "turquoise": ("colour", "Turquoise"),
    "dore": ("colour", "Gold"),
    "argente": ("colour", "Silver"),
    # rayons
    "femme": ("index_group", "Ladieswear"),
    "femmes": ("index_group", "Ladieswear"),
    "homme": ("index_group", "Menswear"),
    "hommes": ("index_group", "Menswear"),
    "enfant": ("index_group", "Baby/Children"),
    "enfants": ("index_group", "Baby/Children"),
    "bebe": ("index_group", "Baby/Children"),
    "bebes": ("index_group", "Baby/Children"),
    # types de produits
    "robe": ("product_type", "Dress"),
    "robes": ("product_type", "Dress"),
    "pantalon": ("product_type", "Trousers"),
    "pantalons": ("product_type", "Trousers"),
    "pull": ("product_type", "Sweater"),
    "pulls": ("product_type", "Sweater"),
    "t-shirt": ("product_type", "T-shirt"),
    "t-shirts": ("product_type", "T-shirt"),
    "tee-shirt": ("product_type", "T-shirt"),
    "jupe": ("product_type", "Skirt"),
    "jupes": ("product_type", "Skirt"),
    "short": ("product_type", "Shorts"),
    "shorts": ("product_type", "Shorts"),
    "chemise": ("product_type", "Shirt"),
    "chemises": ("product_type", "Shirt"),
    "blouse": ("product_type", "Blouse"),
    "blouses": ("product_type", "Blouse"),
    "veste": ("product_type", "Jacket"),
    "vestes": ("product_type", "Jacket"),
    "manteau": ("product_type", "Coat"),
    "manteaux": ("product_type", "Coat"),
    "cardigan": ("product_type", "Cardigan"),
    "cardigans": ("product_type", "Cardigan"),
    "sweat a capuche": ("product_type", "Hoodie"),
    "hoodie": ("product_type", "Hoodie"),
    "soutien-gorge": ("product_type", "Bra"),
    "soutiens-gorge": ("product_type", "Bra"),
    "chaussettes": ("product_type", "Socks"),
    "leggings": ("product_type", "Leggings/Tights"),
    "collants": ("product_type", "Leggings/Tights"),
    "body": ("product_type", "Bodysuit"),
    "debardeur": ("product_type", "Vest top"),
    "debardeurs": ("product_type", "Vest top"),
    "echarpe": ("product_type", "Scarf"),
    "echarpes": ("product_type", "Scarf"),
    "bonnet": ("product_type", "Hat/beanie"),
    "bonnets": ("product_type", "Hat/beanie"),
    "sac": ("product_type", "Bag"),
    "sacs": ("product_type", "Bag"),
    "baskets": ("product_type", "Sneakers"),
    "bottes": ("product_type", "Boots"),
    "pyjama": ("product_type", "Pyjama set"),
    "pyjamas": ("product_type", "Pyjama set"),
}
# Valeurs réelles connues sans base (complétées au démarrage par load_value_catalog)
DEFAULT_VALUES: dict[str, list[str]] = {
    "colour": [
        "Black",
        "White",
        "Off White",
        "Light Beige",
        "Beige",
        "Dark Beige",
        "Grey",
        "Light Grey",
        "Dark Grey",
        "Dark Blue",
        "Blue",
        "Light Blue",
        "Pink",
        "Light Pink",
        "Red",
        "Dark Red",
        "Green",
        "Dark Green",
        "Greenish Khaki",
        "Yellow",
        "Orange",
        "Purple",
        "Turquoise",
        "Gold",
        "Silver",
    ],
    "index_group": ["Ladieswear", "Divided", "Menswear", "Baby/Children", "Sport"],
    "index": [
        "Ladieswear",
        "Divided",
        "Menswear",
        "Children Sizes 92-140",
        "Children Sizes 134-170",
        "Baby Sizes 50-98",
        "Ladies Accessories",
        "Lingeries/Tights",
        "Sport",
    ],
    "product_group": [
        "Garment Upper body",
        "Garment Lower body",
        "Garment Full body",
        "Accessories",
        "Underwear",
        "Shoes",
        "Swimwear",
        "Socks & Tights",
        "Nightwear",
    ],
    "product_type": [
        "Trousers",
        "Dress",
        "Sweater",
        "T-shirt",
        "Top",
        "Blouse",
        "Jacket",
        "Shorts",
        "Shirt",
        "Vest top",
        "Underwear bottom",
        "Skirt",
        "Hoodie",
        "Bra",
        "Socks",
        "Leggings/Tights",
        "Cardigan",
        "Coat",
        "Bodysuit",
        "Scarf",
        "Bag",
        "Hat/beanie",
        "Sneakers",
        "Boots",
        "Pyjama set",
    ],
    "garment": [
        "Jersey Basic",
        "Jersey Fancy",
        "Knitwear",
        "Trousers Denim",
        "Under-, Nightwear",
        "Blouses",
        "Dresses Ladies",
        "Outdoor",
        "Accessories",
        "Shoes",
        "Swimwear",
        "Trousers",
        "Skirt",
        "Shorts",
    ],
}
_DIM_PRIORITY = ["colour", "product_type", "index_group", "product_group", "garment", "index", "section", "department"]
_VALUE_CATALOG: dict[str, list[str]] = {}
_AMBIGUOUS_VALUES = {"Top", "Other", "Unknown", "Basic", "Sport", "Divided"}

CATALOG_SQL = (
    "SELECT 'colour' AS dim, colour_group_name AS val FROM dim_article GROUP BY 2 "
    "UNION ALL SELECT 'product_type', product_type_name FROM dim_article GROUP BY 2 "
    "UNION ALL SELECT 'product_group', product_group_name FROM dim_article GROUP BY 2 "
    "UNION ALL SELECT 'garment', garment_group_name FROM dim_article GROUP BY 2 "
    "UNION ALL SELECT 'index_group', index_group_name FROM dim_article GROUP BY 2 "
    "UNION ALL SELECT 'index', index_name FROM dim_article GROUP BY 2 "
    "UNION ALL SELECT 'section', section_name FROM dim_article GROUP BY 2 "
    "UNION ALL SELECT 'department', department_name FROM dim_article GROUP BY 2"
)


def set_value_catalog(rows: Sequence[Sequence[Any]]) -> None:
    """Valeurs réelles des axes (lues une fois dans la base par text_to_sql.load_catalog)."""
    _VALUE_CATALOG.clear()
    for dim, val in rows:
        if val:
            _VALUE_CATALOG.setdefault(str(dim), []).append(str(val))


def value_catalog() -> dict[str, list[str]]:
    return _VALUE_CATALOG or DEFAULT_VALUES


@dataclass(frozen=True)
class Filter:
    dim: str  # clé de DIMENSIONS, ou « channel_id », « weekend »
    value: str
    label: str  # « couleur Black »

    def condition(self) -> str:
        if self.dim == "channel_id":
            return f"f.channel_id = {int(self.value)}"
        if self.dim == "weekend":
            return "d.is_weekend" if self.value == "true" else "NOT d.is_weekend"
        if self.dim == "season":
            return f"d.season = '{self.value}'"
        if self.dim == "age":
            return f"cu.age_band = '{self.value}'"
        column = DIMENSIONS[self.dim].select
        return f"{column} = '{self.value.replace(chr(39), chr(39) * 2)}'"

    @property
    def phrase(self) -> str:
        """Fin de phrase : « 30 % des articles vendus » + « passent par le canal 2 »."""
        if self.dim == "channel_id":
            return f"passent par le canal {self.value}"
        if self.dim == "weekend":
            return "sont réalisés le week-end" if self.value == "true" else "sont réalisés en semaine"
        if self.dim == "season":
            return f"sont réalisés en saison {self.value}"
        if self.dim == "age":
            return f"concernent les {self.label}"
        return f"concernent {self.label}"

    @property
    def join(self) -> str:
        if self.dim in ("weekend", "season"):
            return "d"
        if self.dim == "age":
            return "cu"
        if self.dim == "channel_id":
            return ""
        return DIMENSIONS[self.dim].join


_AGE_RE = [
    (r"moins de 20 ans|<\s?20|ados?\b|adolescent", "<20"),
    (r"\b20\s?(-|a)\s?29|vingtaine", "20-29"),
    (r"\b30\s?(-|a)\s?39|trentaine", "30-39"),
    (r"\b40\s?(-|a)\s?49|quarantaine", "40-49"),
    (r"\b50\s?(-|a)\s?59|cinquantaine", "50-59"),
    (r"60 ans et plus|plus de 60|60\s?\+|seniors?", "60+"),
]
_SEASON_FR = {"hiver": "hiver", "printemps": "printemps", "ete": "été", "automne": "automne"}


def find_filters(question: str) -> list[Filter]:
    """Filtres de valeur : « robes », « Black », « canal 2 », « le week-end », « les 20-29 ans »..."""
    q = _ascii(question)
    filters: list[Filter] = []
    taken: set[str] = set()

    def add(dim: str, value: str, label: str) -> None:
        if dim not in taken:
            taken.add(dim)
            filters.append(Filter(dim, value, label))

    m = re.search(r"\bcanal\s*(?:n.?\s*)?([12])\b", q)
    if m:
        add("channel_id", m.group(1), f"canal {m.group(1)}")
    if re.search(r"\b(le|les|du|au|pendant le|en) week-?ends?\b", q) and not re.search(
        r"week-?end (ou|vs|et|contre)", q
    ):
        add("weekend", "true", "le week-end")
    elif re.search(r"\ben semaine\b(?! \d)", q) and "par semaine" not in q:
        add("weekend", "false", "en semaine (hors week-end)")
    m = re.search(r"\b(?:en|l'|cet|d'|pendant l'|durant l'|saison d'|au |le )\s?(hiver|printemps|ete|automne)\b", q)
    if m:
        add("season", _SEASON_FR[m.group(1)], f"saison {_SEASON_FR[m.group(1)]}")
    for pattern, band in _AGE_RE:
        if re.search(pattern, q):
            add("age", band, f"clients {band} ans" if band[0].isdigit() else f"clients de tranche {band}")
            break
    # valeurs exactes (casse respectée) : « Black », « Ladieswear », « Garment Upper body »
    catalog = value_catalog()
    quoted = re.findall(r"[«\"']\s*([^«»\"']{2,40}?)\s*[»\"']", question)
    for dim in _DIM_PRIORITY:
        for value in sorted(catalog.get(dim, []), key=len, reverse=True):
            if dim in taken:
                break
            if value in _AMBIGUOUS_VALUES and value not in quoted:
                continue
            if re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", question):
                add(dim, value, f"{DIMENSIONS[dim].label} {value}")
    # synonymes français (les plus longs d'abord : « bleu foncé » avant « bleu »)
    for word in sorted(FR_SYNONYMS, key=len, reverse=True):
        if re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", q):
            dim, value = FR_SYNONYMS[word]
            if dim == "colour" and re.search(r"\bcouleur principale", q):
                continue
            add(dim, value, f"{DIMENSIONS[dim].label} {value}")
    return filters


# --------------------------------------------------------------------------- #
# Plan
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class AnalysisPlan:
    kind: str  # total | ranking | series | comparison | growth | share_of
    measures: tuple[str, ...] = ("units",)
    dimension: str | None = None
    grain: str | None = None
    period: Period | None = None
    comparison: tuple[Period, Period] | None = None
    filters: tuple[Filter, ...] = ()
    top_n: int | None = None
    ascending: bool = False
    with_share: bool = False
    with_variation: bool = False
    share_filter: Filter | None = None
    measure_defaulted: bool = False
    customer_base: bool = False  # « combien de clients compte chaque statut » : base clients, pas les acheteurs
    notes: tuple[str, ...] = field(default=())

    @property
    def measure(self) -> Measure:
        return MEASURES[self.measures[0]]

    @property
    def dim(self) -> Dimension | None:
        return DIMENSIONS.get(self.dimension) if self.dimension else None

    def describe(self, cal: DataCalendar) -> str:
        """Ce qui a été calculé, en mots de tous les jours (donné au LLM et affiché si besoin)."""
        names = " et ".join(MEASURES[m].label for m in self.measures)
        dim = self.dim
        parts = [names]
        if self.kind == "share_of" and self.share_filter:
            parts = [f"part {self.measure.of} qui {self.share_filter.phrase}"]
        elif self.kind == "series":
            parts.append(f"par {GRAINS[self.grain or 'month'].label}")
            if dim:
                parts.append(
                    f"et par {dim.label} ({self.top_n or DEFAULT_SEGMENTS} {dim.plural} principales"
                    + (", les autres regroupées" if self.with_share else "")
                    + ")"
                )
            if self.with_variation:
                parts.append(f"avec la variation {GRAINS[self.grain or 'month'].adverb}")
        elif self.kind == "ranking":
            order = "les plus faibles" if self.ascending else "classement"
            what = dim.label if dim else GRAINS[(self.dimension or "time:day").split(":")[-1]].label
            parts.append(f"par {what} ({order}" + (f", top {self.top_n}" if self.top_n else "") + ")")
        elif self.kind == "comparison" and self.comparison:
            p1, p2 = self.comparison
            parts.append(f"comparés entre {p1.label} et {p2.label}")
            if dim:
                parts.append(f"détaillés par {dim.label}")
        elif self.kind == "growth" and self.comparison and dim:
            p1, p2 = self.comparison
            sens = "en baisse" if self.ascending else "en hausse"
            parts.append(f": {dim.plural} {sens} entre {p1.label} et {p2.label}")
        if self.filters:
            parts.append("pour " + ", ".join(f.label for f in self.filters))
        if self.kind not in ("comparison", "growth"):
            parts.append(scope_text(self.period, cal))
        return " ".join(parts)


def scope_text(period: Period | None, cal: DataCalendar) -> str:
    if period is None:
        return f"sur toute la période disponible (du {cal.first:%d/%m/%Y} au {cal.last:%d/%m/%Y})"
    if period.label.startswith(("du ", "depuis", "le ")):
        return period.label
    if period.label.startswith("année "):
        return f"sur l'{period.label}"
    return f"sur {period.label}"


_DECLINE_RE = re.compile(
    r"\bstock|rupture|couverture|ecoulement|sell.?through|\bmarge|taux de retour|\bretours?\b|previsi|prevoir|"
    r"\bprevu|alerte|definition|\bdefini|c'est quoi|qu'est.ce|comment (se )?calcul|formule|signifie|veut dire|"
    r"\bmethode|\bpourquoi\b|explique|\bregle|convention|\bcorpus|documentation|glossaire"
)
_RANK_RE = re.compile(
    r"\ble(s)? plus\b|\bmeilleur|\btop\b|\bclassement|\bprincipa(les|ux)\b|\bleaders?\b|\ble(s)? mieux\b|"
    r"\bpremiers?\b|\bpremieres?\b|\bdomin|\ble(s)? moins\b|\bpires?\b|\bderniers? du classement|\bflop"
)
_ASC_RE = re.compile(r"\ble(s)? moins\b|\bpires?\b|\bflop|\bderniers? du classement|\bmoins bien")
_SHARE_RE = re.compile(r"\bparts?\b|repartition|\bpoids\b|\bmix\b|contribu|pourcentage|proportion|\bpart du total")
_SHARE_OF_RE = re.compile(
    r"quelle (est la )?part|quel (est le )?pourcentage|quelle proportion|en pourcentage|combien de %"
)
_SERIES_CUE_RE = re.compile(r"evolu|tendance|au fil|dans le temps|courbe|historique|dynamique|trajectoire|saisonnalite")
_VARIATION_RE = re.compile(r"(a|sur) l.?autre|apres|variation|par rapport (a la|au) (precedent|veille)|d.une periode")
_GROWTH_RE = re.compile(
    r"en (forte )?hausse|en (forte )?baisse|progress|croissance|decoll|qui montent|qui baissent|reculent|"
    r"en recul|en chute|chutent|accelere|ralenti"
)
_GROWTH_DOWN_RE = re.compile(r"baisse|recul|chute|baissent|ralenti")
_FOLLOWUP_START_RE = re.compile(
    r"^\s*(et|alors|maintenant|ok|d'accord|donc|mais|plutot|sinon|meme chose|pareil|idem|refais|et si|"
    r"seulement|uniquement|juste|aussi|encore|par contre)\b"
)
_REFERENCE_RE = re.compile(
    r"\b(ces|cette|cet|ce|les memes|la meme|le meme|ca|cela|celles?-ci|ceux-ci|precedent|ci-dessus)\b"
)
_DATA_STATEMENT_RE = re.compile(r"les donnees (sont|vont|couvrent|commencent)|il y a des donnees|tu as les donnees")
_UNKNOWN_TOKEN_ALLOW = {
    "CA",
    "SQL",
    "H",
    "M",
    "HM",
    "P1",
    "P2",
    "KPI",
    "BI",
    "T1",
    "T2",
    "T3",
    "T4",
    "Top",
    "TOP",
    "Quel",
    "Quelle",
    "Quels",
    "Quelles",
    "Combien",
    "Compare",
    "Comment",
    "Et",
    "Pour",
    "Sur",
    "En",
    "Le",
    "La",
    "Les",
    "Des",
    "Du",
    "De",
    "Donne",
    "Montre",
    "Affiche",
    "Classe",
    "Liste",
    "Analyse",
    "Alors",
    "Ok",
    "Peux",
    "Fais",
    "Calcule",
    "Quand",
    "Est",
    "Y",
    "Sept",
    "Août",
}


def _measures_in(q: str) -> list[str]:
    found: list[str] = []
    q = re.sub(r"\([^)]*\)", " ", q)  # « (proxy, indice de CA par couple client-jour) » : simple précision
    masked = q
    for key, pattern in _MEASURE_PATTERNS:
        m = re.search(pattern, masked)
        if m and key not in found:
            found.append(key)
            masked = re.sub(pattern, " ", masked)
    # « ventes » générique ou « vendu » à côté d'une vraie mesure : on garde la mesure précise
    if (
        "units" in found
        and len(found) > 1
        and not re.search(r"\bunite|articles vendus|nombre d.articles|volume|quantite", q)
    ):
        found.remove("units")
    order: dict[str, int] = {}
    for key, pattern in _MEASURE_PATTERNS:
        hit = re.search(pattern, q)
        order[key] = hit.start() if hit else 999
    return sorted(found, key=lambda k: order.get(k, 999))[:3]


def _dimension_in(q: str) -> str | None:
    masked = re.sub(r"\(\s*[a-z_]+\s*\)", " ", q)  # « (colour_group_name) » : déjà couvert par le mot avant
    masked = re.sub(r"\bpar rapport\b", " ", masked)
    hits: list[tuple[int, str]] = []
    for key, pattern in _DIMENSION_PATTERNS:
        m = re.search(pattern, masked)
        if m:
            hits.append((m.start(), key))
            masked = masked[: m.start()] + " " * (m.end() - m.start()) + masked[m.end() :]
    if not hits:
        return None
    return sorted(hits)[0][1]  # « couleurs des robes » : l'axe est le premier cité


def _grain_in(q: str) -> str | None:
    for key, pattern in _GRAIN_PATTERNS:
        if re.search(pattern, q):
            return key
    return None


def _time_ranking(q: str) -> str | None:
    for key, pattern in _TIME_RANKING:
        if re.search(pattern, q):
            return key
    return None


def _top_n(q: str) -> int | None:
    from app.services.periods import _NUMBERS_FR, _number

    num = r"(\d+|" + "|".join(_NUMBERS_FR) + r")"
    for pattern in (
        r"\btop\s*-?\s*" + num + r"\b",
        r"\b" + num + r"\s+(?:premiers|premieres|meilleurs|meilleures|pires|derniers du classement)\b",
        r"\b(?:les|des|aux)\s+"
        + num
        + r"\s+(?!derni|premi|jours|semaines|mois|ans|annees)[a-z'\-]+(?:\s+[a-z'\-()_]+){0,6}?\s+(?:les\s+)?(?:plus|moins|mieux)\b",
        r"\b(?:les|des)\s+"
        + num
        + r"\s+(couleurs|categories|produits|types|groupes|familles|rayons|departements|sections|motifs)\b",
        r"\bles\s+" + num + r"\s+(?:jours|semaines|mois)\s+(?:ou|qui|avec|ayant)\b",
    ):
        m = re.search(pattern, q)
        if m:
            n = _number(m.group(1))
            if n and n <= 100:
                return n
    return None


def _unknown_entities(question: str) -> list[str]:
    """Mots propres non reconnus (un filtre que le plan ignorerait) : le plan préfère alors laisser la main au LLM."""
    text = re.sub(r"\([^)]*_[^)]*\)", " ", question)  # (colour_group_name)
    known = {v for values in value_catalog().values() for v in values for v in v.split()}
    out = []
    for i, token in enumerate(re.findall(r"[A-Za-zÀ-ÿ][\w/&'-]*", text)):
        if not token[0].isupper() or token in _UNKNOWN_TOKEN_ALLOW or token in known:
            continue
        if i == 0 or _ascii(token) in FR_SYNONYMS or re.fullmatch(r"[A-Z]{1,2}\d?", token):
            continue
        from app.services.periods import _MONTHS_ASCII

        if _ascii(token) in _MONTHS_ASCII:
            continue
        out.append(token)
    return out


def is_followup(question: str, has_previous: bool) -> bool:
    if not has_previous:
        return False
    q = _ascii(question)
    return bool(
        _FOLLOWUP_START_RE.search(q)
        or _DATA_STATEMENT_RE.search(q)
        or (_REFERENCE_RE.search(q) and len(q.split()) <= 16)
        or len(q.split()) <= 6
    )


def _default_grain(period: Period | None, cal: DataCalendar) -> str:
    start, end = (period.start, period.end) if period else (cal.first, cal.last)
    days = (end - start).days + 1
    if days <= 45:
        return "day"
    if days <= 200:
        return "week"
    return "month"


def _growth_windows(period: Period | None, cal: DataCalendar) -> tuple[Period, Period]:
    if period is not None:
        before = previous_period(period, cal)
        if before is not None:
            return before, period
    end2 = cal.last
    start2 = end2 - dt.timedelta(days=GROWTH_WINDOW_DAYS - 1)
    end1 = start2 - dt.timedelta(days=1)
    start1 = end1 - dt.timedelta(days=GROWTH_WINDOW_DAYS - 1)
    return (
        _clip(f"les 4 semaines précédentes (du {start1:%d/%m/%Y} au {end1:%d/%m/%Y})", start1, end1, cal),
        _clip(f"les 4 dernières semaines (du {start2:%d/%m/%Y} au {end2:%d/%m/%Y})", start2, end2, cal),
    )


def plan_question(question: str, cal: DataCalendar, previous: AnalysisPlan | None = None) -> AnalysisPlan | None:
    """Plan d'analyse de la question ; None si le plan ne sait pas la lire (le LLM prend alors le relais)."""
    q = _ascii(question)
    if _DECLINE_RE.search(q):
        return None
    followup = is_followup(question, previous is not None)
    measures = _measures_in(q)
    dimension = _dimension_in(q)
    grain = _grain_in(q)
    time_rank = _time_ranking(q)
    filters = find_filters(question)
    rank_cue = bool(_RANK_RE.search(q))
    series_cue = bool(_SERIES_CUE_RE.search(q))
    growth_cue = bool(_GROWTH_RE.search(q))
    share_cue = bool(_SHARE_RE.search(q))
    has_content = bool(measures or dimension or grain or time_rank or rank_cue or series_cue or growth_cue)
    if not has_content and not followup:
        return None
    if _unknown_entities(question):
        return None
    # filtre et axe sur la même colonne (« les robes par couleur » : filtre robe, axe couleur — OK ;
    # « par couleur ... noir » : le filtre l'emporte seulement s'il n'y a pas d'axe explicite)
    same = [f for f in filters if f.dim == dimension]
    if same and dimension:
        # « articles de couleur Black » : le mot de l'axe sert à introduire une valeur -> filtre, pas d'axe
        word = _ascii(DIMENSIONS[dimension].label)
        if any(re.search(rf"\b{re.escape(word)}s?\s+(?:\w+\s+)?{re.escape(_ascii(f.value))}\b", q) for f in same):
            dimension = None
    filters = [f for f in filters if f.dim != dimension]

    # --- héritage de la question précédente (relances) ---
    measure_defaulted = False
    if not measures:
        if previous is not None:
            measures = list(previous.measures)
        else:
            measures, measure_defaulted = ["units"], True
    inherit = followup and previous is not None
    if inherit and previous is not None:
        if dimension is None and previous.dimension and not time_rank:
            dimension = previous.dimension
        if not filters:
            filters = list(previous.filters)
        if (
            grain is None
            and not (rank_cue or time_rank)
            and previous.kind == "series"
            and not _DATA_STATEMENT_RE.search(q)
        ):
            grain = previous.grain if not series_cue else grain

    # --- périodes ---
    comparison = None
    strong_compare = bool(re.search(r"compar|par rapport|\bvs\b|versus|\bcontre\b|difference|ecart", q))
    period = resolve_range(question, cal)
    if period is not None and strong_compare and not grain:
        comparison, period = range_endpoints(question, cal), None
    if period is None and comparison is None:
        comparison = resolve_comparison(question, cal)
        if comparison is not None and (grain or series_cue) and not strong_compare:
            comparison = None
        if comparison is None:
            period = find_period(question, cal)
    if period is not None and period.outside:
        return None  # réponse « hors période » gérée par le service
    if period is not None and period.start <= cal.first and period.end >= cal.last:
        period = None  # toute la période
    if is_full_period(question):
        period = None
    elif (
        inherit and previous is not None and period is None and comparison is None and not _DATA_STATEMENT_RE.search(q)
    ):
        period = previous.period
        if previous.kind == "comparison" and not (grain or series_cue or rank_cue):
            comparison = previous.comparison

    # --- type d'analyse ---
    top_n = _top_n(q)
    ascending = bool(_ASC_RE.search(q))
    share_filter = None
    if _SHARE_OF_RE.search(q) and filters and dimension is None:
        share_filter, filters = filters[-1], filters[:-1]
        return AnalysisPlan(
            "share_of",
            tuple(measures[:1]),
            None,
            None,
            period,
            None,
            tuple(filters),
            None,
            share_filter=share_filter,
            measure_defaulted=measure_defaulted,
        )
    if growth_cue and dimension and not grain:
        p1, p2 = comparison or _growth_windows(period, cal)
        return AnalysisPlan(
            "growth",
            tuple(measures[:1]),
            dimension,
            None,
            None,
            (p1, p2),
            tuple(filters),
            top_n or DEFAULT_RANKING,
            ascending=bool(_GROWTH_DOWN_RE.search(q)),
            measure_defaulted=measure_defaulted,
        )
    if comparison is not None:
        return AnalysisPlan(
            "comparison",
            tuple(measures),
            dimension,
            None,
            None,
            comparison,
            tuple(filters),
            top_n or (DEFAULT_RANKING if dimension else None),
            measure_defaulted=measure_defaulted,
        )
    if inherit and previous is not None and previous.kind == "series" and grain is None and not (rank_cue or time_rank):
        grain = previous.grain
    if grain is None and series_cue and not time_rank:
        grain = _default_grain(period, cal)
    if grain is not None:
        segments = top_n or (
            previous.top_n if inherit and previous and previous.top_n and previous.dimension == dimension else None
        )
        dim = DIMENSIONS.get(dimension) if dimension else None
        if dim is not None and dim.join == "d":
            dimension, dim = None, None
        if dim is not None:
            segments = segments or DEFAULT_SEGMENTS
        with_share = share_cue or (inherit and previous is not None and previous.with_share and dim is not None)
        with_variation = (
            bool(_VARIATION_RE.search(q)) or grain in ("day",) or bool(re.search(r"variation|croissance", q))
        )
        plan = AnalysisPlan(
            "series",
            tuple(measures),
            dimension,
            grain,
            period,
            None,
            tuple(filters),
            segments,
            with_share=with_share and dim is not None,
            with_variation=with_variation and dim is None,
            measure_defaulted=measure_defaulted,
        )
        return _fit_rows(plan, cal)
    if time_rank and (rank_cue or "quel" in q):
        n_time = top_n or (
            1 if re.search(r"\bquel(le)? (jour|date|mois|semaine|trimestre|annee)\b", q) else DEFAULT_RANKING
        )
        return AnalysisPlan(
            "ranking",
            tuple(measures),
            f"time:{time_rank}",
            None,
            period,
            None,
            tuple(filters),
            n_time,
            ascending,
            measure_defaulted=measure_defaulted,
        )
    if dimension:
        dim = DIMENSIONS[dimension]
        customer_base = (
            measures == ["clients"]
            and dim.join == "cu"
            and period is None
            and not filters
            and not re.search(r"achet|actifs|ont commande|clientes? qui", q)
        )
        n: int | None
        if rank_cue or top_n:
            n = top_n or (
                1
                if re.search(r"^\s*(quel|quelle)\s", q) and not re.search(r"\b(quels|quelles)\b", q)
                else DEFAULT_RANKING
            )
        elif inherit and previous is not None and previous.dimension == dimension and previous.top_n:
            n = previous.top_n
        else:
            n = None if dim.small else DISTRIBUTION_ROWS
        return AnalysisPlan(
            "ranking",
            tuple(measures),
            dimension,
            None,
            period,
            None,
            tuple(filters),
            n,
            ascending,
            with_share=MEASURES[measures[0]].additive,
            measure_defaulted=measure_defaulted,
            customer_base=customer_base,
        )
    if rank_cue and not measures:
        return None
    return AnalysisPlan(
        "total", tuple(measures), None, None, period, None, tuple(filters), measure_defaulted=measure_defaulted
    )


def _periods_count(grain: str, period: Period | None, cal: DataCalendar) -> int:
    start, end = (period.start, period.end) if period else (cal.first, cal.last)
    days = (end - start).days + 1
    return {
        "day": days,
        "week": days // 7 + 2,
        "month": days // 28 + 2,
        "quarter": days // 90 + 2,
        "year": end.year - start.year + 1,
    }[grain]


def _fit_rows(plan: AnalysisPlan, cal: DataCalendar) -> AnalysisPlan:
    """Série trop longue pour être affichée (jour x segments sur 2 ans) : granularité plus large, et on le dit."""
    order = ["day", "week", "month", "quarter", "year"]
    grain = plan.grain or "month"
    width = (plan.top_n or 1) + (1 if plan.with_share else 0) if plan.dimension else 1
    while _periods_count(grain, plan.period, cal) * width > SERIES_MAX_ROWS and grain != "year":
        grain = order[order.index(grain) + 1]
    if grain != plan.grain:
        note = (
            f"La série {GRAINS[plan.grain or 'month'].adverb} aurait dépassé {SERIES_MAX_ROWS} lignes : "
            f"elle est présentée par {GRAINS[grain].label}."
        )
        return replace(plan, grain=grain, notes=plan.notes + (note,))
    return plan


def drill_plan(previous: AnalysisPlan, cal: DataCalendar) -> AnalysisPlan:
    """« Analyse ces résultats » : même mesure et mêmes filtres, décomposés par un segment, sur deux périodes."""
    comparison = previous.comparison
    if comparison is None and previous.period is not None:
        before = previous_period(previous.period, cal)
        comparison = (before, previous.period) if before is not None else None
    if comparison is None:
        last_month_start = cal.last.replace(day=1)
        prev_end = last_month_start - dt.timedelta(days=1)
        comparison = (
            _clip(f"{prev_end:%m/%Y}", prev_end.replace(day=1), prev_end, cal),
            _clip(f"{cal.last:%m/%Y} (partiel)", last_month_start, cal.last, cal),
        )
    nxt = {
        "product_group": "product_type",
        "product_type": "colour",
        "colour": "product_type",
        "index_group": "product_group",
    }
    dimension = nxt.get(previous.dimension or "", "product_group") if previous.dimension else "product_group"
    return AnalysisPlan(
        "comparison", previous.measures[:1], dimension, None, None, comparison, previous.filters, DEFAULT_RANKING
    )


# --------------------------------------------------------------------------- #
# SQL
# --------------------------------------------------------------------------- #
_JOINS = {
    "a": "JOIN dim_article a USING (article_id)",
    "d": "JOIN dim_date d USING (date_key)",
    "cu": "JOIN dim_customer cu USING (customer_key)",
    "ch": "JOIN dim_channel ch USING (channel_id)",
}


def _from(needed: set[str]) -> str:
    parts = ["FROM fact_sales f"] + [_JOINS[j] for j in ("a", "d", "cu", "ch") if j in needed]
    return " ".join(parts)


def _between(p: Period) -> str:
    return f"f.date_key BETWEEN {p.start_key} AND {p.end_key}"


def _where(conditions: list[str]) -> str:
    conditions = [c for c in conditions if c]
    return (" WHERE " + " AND ".join(conditions)) if conditions else ""


def _time_dimension(plan: AnalysisPlan) -> Grain | None:
    if plan.dimension and plan.dimension.startswith("time:"):
        return GRAINS[plan.dimension.split(":", 1)[1]]
    return None


def render_sql(plan: AnalysisPlan, cal: DataCalendar) -> tuple[str, int]:
    """Requête SQL du plan et nombre maximal de lignes attendu."""
    needed = {f.join for f in plan.filters if f.join}
    conditions = [f.condition() for f in plan.filters]
    if plan.period is not None:
        conditions.insert(0, _between(plan.period))
    m = plan.measure

    if plan.kind == "share_of" and plan.share_filter is not None:
        sf = plan.share_filter
        needed |= {sf.join} - {""}
        flt = f" FILTER (WHERE {sf.condition()})"
        sql = (
            f"SELECT round(100.0 * {m.raw(flt)} / NULLIF({m.raw()}, 0), 1) AS part_pct "
            f"{_from(needed)}{_where(conditions)}"
        )
        return sql, 1

    if plan.kind == "total":
        total_cols = ", ".join(f"{MEASURES[k].sql()} AS {k}" for k in plan.measures)
        return f"SELECT {total_cols} {_from(needed)}{_where(conditions)}", 1

    if plan.kind == "ranking":
        tgrain = _time_dimension(plan)
        if tgrain is not None:
            needed.add("d")
            select, group, key = tgrain.select, tgrain.group, tgrain.key
            order_natural = None
        else:
            dim = plan.dim
            assert dim is not None
            if plan.customer_base:
                lim_txt = f" LIMIT {plan.top_n}" if plan.top_n else ""
                return (
                    f"SELECT {dim.select} AS {dim.key}, count(*) AS clients FROM dim_customer cu "
                    f"GROUP BY {dim.group} ORDER BY clients DESC{lim_txt}",
                    plan.top_n or 50,
                )
            if dim.join:
                needed.add(dim.join)
            select, group, key = dim.select, dim.group, dim.key
            order_natural = dim.natural_order if dim.small and not plan.top_n else None
        cols = [f"{select} AS {key}"] + [f"{MEASURES[k].sql()} AS {k}" for k in plan.measures]
        if plan.with_share and m.additive:
            cols.append(f"round(100.0 * {m.raw()} / sum({m.raw()}) OVER (), 1) AS part_{m.key}_pct")
        order = order_natural or f"{m.key} {'ASC' if plan.ascending else 'DESC'}"
        limit = plan.top_n or 50
        return (
            f"SELECT {', '.join(cols)} {_from(needed)}{_where(conditions)} GROUP BY {group} "
            f"ORDER BY {order} LIMIT {limit}",
            limit,
        )

    if plan.kind == "series":
        grain = GRAINS[plan.grain or "month"]
        needed.add("d")
        dim = plan.dim
        if dim is None:
            cols = [f"{grain.select} AS {grain.key}"] + [f"{MEASURES[k].sql()} AS {k}" for k in plan.measures]
            if plan.with_variation:
                lag = f"lag({m.raw()}) OVER (ORDER BY {grain.group})"
                cols.append(f"round(100.0 * ({m.raw()} - {lag}) / NULLIF({lag}, 0), 1) AS variation_pct")
            return (
                f"SELECT {', '.join(cols)} {_from(needed)}{_where(conditions)} GROUP BY {grain.group} "
                f"ORDER BY {grain.group} LIMIT {SERIES_MAX_ROWS}",
                SERIES_MAX_ROWS,
            )
        if dim.join:
            needed.add(dim.join)
        n_seg = plan.top_n or DEFAULT_SEGMENTS
        top_needed = {f.join for f in plan.filters if f.join} | {dim.join}
        top = (
            f"WITH top_seg AS (SELECT {dim.select} AS seg {_from(top_needed)}{_where(conditions)} "
            f"GROUP BY {dim.group} ORDER BY {m.raw()} DESC LIMIT {n_seg}) "
        )
        if plan.with_share:
            seg = f"CASE WHEN {dim.select} IN (SELECT seg FROM top_seg) THEN {dim.select} ELSE 'Autres' END"
            cond = conditions
        else:
            seg = dim.select
            cond = conditions + [f"{dim.select} IN (SELECT seg FROM top_seg)"]
        cols = [f"{grain.select} AS {grain.key}", f"{seg} AS {dim.key}"] + [
            f"{MEASURES[x].sql()} AS {x}" for x in plan.measures
        ]
        if plan.with_share and m.additive:
            cols.append(
                f"round(100.0 * {m.raw()} / sum({m.raw()}) OVER (PARTITION BY {grain.group}), 1) AS part_{m.key}_pct"
            )
        return (
            top + f"SELECT {', '.join(cols)} {_from(needed)}{_where(cond)} GROUP BY {grain.group}, 2 "
            f"ORDER BY {grain.group}, {m.key} DESC LIMIT {SERIES_MAX_ROWS}",
            SERIES_MAX_ROWS,
        )

    if plan.kind in ("comparison", "growth") and plan.comparison is not None:
        p1, p2 = plan.comparison
        both = f"({_between(p1)} OR {_between(p2)})"
        dim = plan.dim
        if dim is None:
            label = f"CASE WHEN {_between(p1)} THEN 'P1 {p1.short}' ELSE 'P2 {p2.short}' END"
            cols = [f"{label} AS periode"] + [f"{MEASURES[k].sql()} AS {k}" for k in plan.measures]
            cols.append("count(DISTINCT f.date_key) AS nb_jours")
            return (f"SELECT {', '.join(cols)} {_from(needed)}{_where([both] + conditions)} GROUP BY 1 ORDER BY 1", 2)
        if dim.join:
            needed.add(dim.join)
        f1, f2 = f" FILTER (WHERE {_between(p1)})", f" FILTER (WHERE {_between(p2)})"
        cols = [f"{dim.select} AS {dim.key}"]
        for k in plan.measures[:2]:
            cols += [f"{MEASURES[k].sql(f1)} AS {k}_p1", f"{MEASURES[k].sql(f2)} AS {k}_p2"]
        cols.append(f"round(100.0 * ({m.raw(f2)} - {m.raw(f1)}) / NULLIF({m.raw(f1)}, 0), 1) AS evolution_pct")
        n = plan.top_n or DEFAULT_RANKING
        if plan.kind == "growth":
            having = f" HAVING count(*){f1} >= {GROWTH_MIN_UNITS}"
            order = f"evolution_pct {'ASC' if plan.ascending else 'DESC'} NULLS LAST"
        else:
            having = ""
            order = f"abs({m.raw(f2)} - {m.raw(f1)}) DESC"
        return (
            f"SELECT {', '.join(cols)} {_from(needed)}{_where([both] + conditions)} GROUP BY {dim.group}"
            f"{having} ORDER BY {order} LIMIT {n}",
            n,
        )
    raise ValueError(f"plan non rendu : {plan.kind}")


# --------------------------------------------------------------------------- #
# Faits calculés (en Python, sur TOUTES les lignes) — formulés en langage naturel
# --------------------------------------------------------------------------- #
def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pct_change(a: float, b: float) -> float | None:
    return (b - a) / abs(a) * 100 if a else None


def _signed(pct: float | None) -> str:
    if pct is None:
        return "n/a"
    if abs(pct) < 0.05:
        return "stable (0 %)"
    return f"{'+' if pct > 0 else '−'}{fmt(abs(pct), pct=True)} %"


def _move(pct: float | None) -> str:
    if pct is None:
        return "sans base de comparaison"
    if abs(pct) < 0.5:
        return "quasi stable"
    return ("en hausse de " if pct > 0 else "en baisse de ") + f"{fmt(abs(pct), pct=True)} %"


def _gap_sentence(name1: str, a: float, name2: str, b: float) -> str:
    if b <= 0:
        return ""
    ratio = a / b
    if ratio >= 1.5:
        return f"{name1} fait {fmt(ratio)} fois plus que {name2}"
    diff = (ratio - 1) * 100
    if diff < 0.5:
        return f"{name1} et {name2} sont quasiment à égalité (écart inférieur à 0,5 %)"
    return f"{name1} devance {name2} de {fmt(diff, pct=True)} %"


def _period_days(grain: str, label: Any, cal: DataCalendar, within: Period | None = None) -> tuple[int, int] | None:
    """(jours avec données, jours du calendrier) d'une période de la série : repère les mois incomplets."""
    try:
        text = str(label)
        if grain == "month":
            y, mth = int(text[:4]), int(text[5:7])
            start, end = dt.date(y, mth, 1), _month_end(y, mth)
        elif grain == "quarter":
            y, qn = int(text[:4]), int(text[-1])
            start, end = dt.date(y, 3 * qn - 2, 1), _month_end(y, 3 * qn)
        elif grain == "year":
            y = int(float(text))
            start, end = dt.date(y, 1, 1), dt.date(y, 12, 31)
        elif grain == "week":
            start = dt.date.fromisoformat(text[:10])
            end = start + dt.timedelta(days=6)
        else:
            return None
    except (ValueError, IndexError):
        return None
    first, last = cal.first, cal.last
    if within is not None:
        first, last = max(first, within.start), min(last, within.end)
    real = (min(end, last) - max(start, first)).days + 1
    return max(real, 0), (end - start).days + 1


def _plural(word: str, n: int) -> str:
    if n <= 1 or word.endswith(("s", "x")):
        return word
    return word + "s"


def _complete(grain: str, label: Any, cal: DataCalendar, within: Period | None = None) -> bool:
    days = _period_days(grain, label, cal, within)
    return days is None or days[0] >= days[1]


def compute_plan_facts(
    plan: AnalysisPlan,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    cal: DataCalendar,
    limit: int | None = None,
) -> list[str]:
    """Faits exacts, en mots de tous les jours, calculés sur TOUTES les lignes du résultat."""
    facts: list[str] = list(plan.notes)
    if any(k in ("paniers", "panier_moyen", "articles_par_panier") for k in plan.measures):
        facts.append(BASKET_NOTE)
    if not rows:
        return facts + ["Aucune vente ne correspond à cette demande sur la période."]
    cols = [c.lower() for c in columns]
    m = plan.measure
    mi = cols.index(m.key) if m.key in cols else None
    label = m.label

    if plan.kind == "share_of" and plan.share_filter:
        value = _num(rows[0][0])
        if value is not None:
            facts.append(f"{fmt(value, pct=True)} % {m.of} {plan.share_filter.phrase}, {scope_text(plan.period, cal)}.")
        return facts

    if plan.kind == "total":
        for k in plan.measures:
            v = _num(rows[0][cols.index(k)]) if k in cols else None
            if v is None:
                continue
            facts.append(
                f"{MEASURES[k].label[:1].upper() + MEASURES[k].label[1:]} : {fmt(v)}, {scope_text(plan.period, cal)}."
            )
            start, end = (plan.period.start, plan.period.end) if plan.period else (cal.first, cal.last)
            days = (end - start).days + 1
            if MEASURES[k].additive and days > 1:
                facts.append(f"Soit {fmt(v / days)} {MEASURES[k].unit} par jour en moyenne sur {days} jours.")
        return facts

    if plan.kind == "ranking" and mi is not None:
        tgrain = _time_dimension(plan)
        lab = 0
        values: list[tuple[str, float]] = []
        for r in rows:
            v = _num(r[mi])
            if v is not None:
                values.append((str(r[lab]), v))
        if not values:
            return facts
        pct_i = cols.index(f"part_{m.key}_pct") if f"part_{m.key}_pct" in cols else None
        what = tgrain.label if tgrain else (plan.dim.label if plan.dim else "segment")
        first_name, first_v = values[0]
        head = "le plus faible" if plan.ascending else "en tête"
        share = (
            f", soit {fmt(rows[0][pct_i], pct=True)} % du total"
            if pct_i is not None and _num(rows[0][pct_i]) is not None
            else ""
        )
        if plan.dim and plan.dim.small and not plan.top_n:
            best = max(values, key=lambda x: x[1])
            worst = min(values, key=lambda x: x[1])
            facts.append(
                f"Le plus fort : {best[0]} ({label} : {fmt(best[1])}) ; le plus faible : {worst[0]} "
                f"({fmt(worst[1])}). Valeurs par {plan.dim.label} : "
                + ", ".join(f"{n} {fmt(v)}" for n, v in values[:12])
                + "."
            )
        else:
            facts.append(f"{what[:1].upper() + what[1:]} {head} : {first_name} avec {fmt(first_v)} {m.unit}{share}.")
        if len(values) >= 2 and not plan.ascending and not (plan.dim and plan.dim.small and not plan.top_n):
            (n2, v2) = values[1]
            gap = _gap_sentence(first_name, first_v, n2, v2)
            share2 = (
                f" ({fmt(rows[1][pct_i], pct=True)} %)"
                if pct_i is not None and _num(rows[1][pct_i]) is not None
                else ""
            )
            facts.append(f"2e : {n2} avec {fmt(v2)}{share2}" + (f" ; {gap}." if gap else "."))
        if pct_i is not None and not plan.ascending:
            shares = [_num(r[pct_i]) or 0.0 for r in rows]
            if len(shares) >= 3:
                facts.append(f"Les 3 premiers cumulent {fmt(sum(shares[:3]), pct=True)} % du total.")
            if sum(shares) < 99.5:
                facts.append(
                    f"Les {len(rows)} lignes affichées représentent {fmt(sum(shares), pct=True)} % du total ; "
                    f"le reste est réparti sur les autres {plan.dim.plural if plan.dim else 'segments'}."
                )
        if limit and len(rows) >= limit and plan.top_n is None:
            facts.append(f"Seules les {limit} premières lignes sont affichées.")
        return facts

    if plan.kind == "series" and mi is not None:
        grain = plan.grain or "month"
        t = 0
        if plan.dim is None:
            points: list[tuple[Any, float]] = []
            for r in rows:
                v = _num(r[mi])
                if v is not None:
                    points.append((r[t], v))
            if not points:
                return facts
            facts.append(
                f"La série compte {len(points)} {_plural(GRAINS[grain].label, len(points))}, "
                f"de {points[0][0]} à {points[-1][0]} : toutes les périodes sont analysées."
            )
            partial = [str(p[0]) for p in points if not _complete(grain, p[0], cal, plan.period)]
            full = [p for p in points if _complete(grain, p[0], cal, plan.period)]
            if len(full) < 2:
                # trop peu de périodes complètes (ex. années 2018 et 2020 partielles) : moyenne par jour
                full = [
                    (p[0], p[1] / max((_period_days(grain, p[0], cal, plan.period) or (1, 1))[0], 1)) for p in points
                ]
                if partial:
                    facts.append(
                        f"Périodes incomplètes : {', '.join(partial[:3])} ; les comparaisons ci-dessous "
                        f"portent donc sur la moyenne PAR JOUR ({label} par jour) de chaque {GRAINS[grain].label}."
                    )
                partial = []
            elif partial:
                facts.append(
                    f"Périodes incomplètes (pas toutes les journées dans les données) : {', '.join(partial[:3])} ; "
                    "elles sont exclues des comparaisons ci-dessous."
                )
            if len(full) >= 2:
                (a_l, a), (b_l, b) = full[0], full[-1]
                facts.append(
                    f"De {a_l} à {b_l}, {m.subject} passe de {fmt(a)} à {fmt(b)} ({_signed(_pct_change(a, b))})."
                )
            best = max(full, key=lambda p: p[1])
            worst = min(full, key=lambda p: p[1])
            facts.append(f"Pic : {fmt(best[1])} {m.unit} ({best[0]}) ; creux : {fmt(worst[1])} ({worst[0]}).")
            avg = sum(p[1] for p in full) / len(full)
            facts.append(f"Moyenne : {fmt(avg)} {m.unit} par {GRAINS[grain].label}.")
            if len(full) >= 3:
                changes: list[tuple[Any, float, Any]] = []
                for i in range(1, len(full)):
                    pc = _pct_change(full[i - 1][1], full[i][1])
                    if pc is not None:
                        changes.append((full[i][0], pc, full[i - 1][0]))
                if changes:
                    up = max(changes, key=lambda c: c[1])
                    down = min(changes, key=lambda c: c[1])
                    if up[1] > 0:
                        facts.append(
                            f"Plus forte hausse {GRAINS[grain].adverb} : {up[0]} ({_signed(up[1])} par rapport à {up[2]})."
                        )
                    if down[1] < 0:
                        facts.append(
                            f"Plus forte baisse {GRAINS[grain].adverb} : {down[0]} ({_signed(down[1])} par rapport à {down[2]})."
                        )
                    last = changes[-1]
                    facts.append(f"Dernière variation : {last[0]} est {_move(last[1])} par rapport à {last[2]}.")
                half = len(full) // 2
                first_half = sum(p[1] for p in full[:half]) / half
                second_half = sum(p[1] for p in full[-half:]) / half
                facts.append(
                    f"Tendance : la seconde moitié de la série est {_move(_pct_change(first_half, second_half))} "
                    "par rapport à la première."
                )
            return facts
        # série par segment (format long : période, segment, mesure[, part])
        seg_i = 1
        pct_i = cols.index(f"part_{m.key}_pct") if f"part_{m.key}_pct" in cols else None
        periods: list[Any] = []
        by_seg: dict[str, dict[Any, tuple[float, float | None]]] = {}
        for r in rows:
            if r[t] not in periods:
                periods.append(r[t])
            v = _num(r[mi])
            if v is None:
                continue
            by_seg.setdefault(str(r[seg_i]), {})[r[t]] = (v, _num(r[pct_i]) if pct_i is not None else None)
        complete = [p for p in periods if _complete(grain, p, cal, plan.period)]
        # parts : comparables même sur une période incomplète ; volumes : seulement entre périodes complètes
        full = periods if plan.with_share or len(complete) < 2 else complete
        seg_names = sorted(by_seg, key=lambda s: (s == "Autres", -sum(v for v, _ in by_seg[s].values())))
        facts.append(
            f"La série couvre {len(periods)} {_plural(GRAINS[grain].label, len(periods))} "
            f"(de {periods[0]} à {periods[-1]}) pour {len(seg_names)} {plan.dim.plural} : toutes les périodes sont analysées."
        )
        partial = [str(p) for p in periods if not _complete(grain, p, cal, plan.period)]
        if partial and full is complete:
            facts.append(f"Périodes incomplètes, exclues des comparaisons : {', '.join(partial[:3])}.")
        elif partial:
            facts.append(
                f"Périodes incomplètes : {', '.join(partial[:3])} (les parts restent comparables, pas les volumes)."
            )
        grand = sum(v for s in by_seg.values() for v, _ in s.values())
        totals = ", ".join(
            f"{s} {fmt(sum(v for v, _ in by_seg[s].values()))}"
            + (
                f" ({fmt(100 * sum(v for v, _ in by_seg[s].values()) / grand, pct=True)} %)"
                if grand and m.additive
                else ""
            )
            for s in seg_names[:6]
        )
        facts.append(f"Total sur la période ({label}) : {totals}.")
        if len(full) >= 2:
            a_p, b_p = full[0], full[-1]
            lines: list[str] = []
            moves: list[tuple[str, float]] = []
            for seg in seg_names[:6]:
                start_v, end_v = by_seg[seg].get(a_p), by_seg[seg].get(b_p)
                if not start_v or not end_v:
                    continue
                s1, s2 = start_v[1], end_v[1]
                if plan.with_share and s1 is not None and s2 is not None:
                    pts = s2 - s1
                    moves.append((seg, pts))
                    sign = "+" if pts >= 0 else "−"
                    lines.append(
                        f"{seg} {fmt(s1, pct=True)} % → {fmt(s2, pct=True)} % ({sign}{fmt(abs(pts), pct=True)} pt)"
                    )
                else:
                    ch = _pct_change(start_v[0], end_v[0])
                    moves.append((seg, ch or 0.0))
                    lines.append(f"{seg} {fmt(start_v[0])} → {fmt(end_v[0])} ({_signed(ch)})")
            what = "Part du total" if plan.with_share else label[:1].upper() + label[1:]
            if lines:
                facts.append(f"{what} entre {a_p} et {b_p} : " + " ; ".join(lines) + ".")
            if moves:
                rise = max(moves, key=lambda x: x[1])
                fall = min(moves, key=lambda x: x[1])
                unit = " pt de part" if plan.with_share else " %"
                if rise[1] > 0:
                    facts.append(f"Plus forte progression : {rise[0]} (+{fmt(rise[1], pct=True)}{unit}).")
                if fall[1] < 0:
                    facts.append(f"Plus fort recul : {fall[0]} (−{fmt(abs(fall[1]), pct=True)}{unit}).")
        leaders: dict[str, int] = {}
        for p in periods:
            ranked = sorted(
                ((s, by_seg[s][p][0]) for s in by_seg if p in by_seg[s] and s != "Autres"), key=lambda x: -x[1]
            )
            if ranked:
                leaders[ranked[0][0]] = leaders.get(ranked[0][0], 0) + 1
        if leaders:
            lead = max(leaders, key=lambda k: leaders[k])
            facts.append(
                f"{lead} est en tête sur {leaders[lead]} {_plural(GRAINS[grain].label, leaders[lead])} sur {len(periods)}."
            )
        if limit and len(rows) >= limit:
            facts.append(f"Attention : résultat tronqué à {limit} lignes, la fin de la série manque.")
        return facts

    if plan.kind in ("comparison", "growth") and plan.comparison:
        p1, p2 = plan.comparison
        n1, n2 = p1.short, p2.short
        if plan.dim is None:
            first, second = rows[0], rows[-1]
            if str(first[0]).startswith("P2"):
                first, second = second, first
            d_i = cols.index("nb_jours") if "nb_jours" in cols else None
            d1 = int(_num(first[d_i]) or 0) if d_i is not None else p1.days
            d2 = int(_num(second[d_i]) or 0) if d_i is not None else p2.days
            for k in plan.measures:
                if k not in cols:
                    continue
                i = cols.index(k)
                a, b = _num(first[i]) or 0.0, _num(second[i]) or 0.0
                facts.append(
                    f"{MEASURES[k].label[:1].upper() + MEASURES[k].label[1:]} : {fmt(a)} ({n1}) contre {fmt(b)} ({n2}), "
                    f"{_move(_pct_change(a, b))}."
                )
                if d1 and d2 and d1 != d2 and MEASURES[k].additive:
                    facts.append(
                        f"Par jour : {fmt(a / d1)} ({n1}, {d1} jours) contre {fmt(b / d2)} ({n2}, {d2} jours), "
                        f"{_move(_pct_change(a / d1, b / d2))} : c'est la comparaison juste, les durées diffèrent."
                    )
            return facts
        k1, k2 = f"{m.key}_p1", f"{m.key}_p2"
        if k1 not in cols or k2 not in cols:
            return facts
        i1, i2 = cols.index(k1), cols.index(k2)
        a = sum(_num(r[i1]) or 0.0 for r in rows)
        b = sum(_num(r[i2]) or 0.0 for r in rows)
        if plan.kind == "growth":
            sens = "en baisse" if plan.ascending else "en hausse"
            facts.append(
                f"{plan.dim.plural[:1].upper() + plan.dim.plural[1:]} les plus {sens} ({label}) entre {p1.label} et {p2.label} "
                f"(seuls les segments d'au moins {GROWTH_MIN_UNITS} articles vendus au départ sont classés) :"
            )
            for r in rows[:5]:
                facts.append(
                    f"{r[0]} : {fmt(_num(r[i1]) or 0)} → {fmt(_num(r[i2]) or 0)} ({_signed(_pct_change(_num(r[i1]) or 0, _num(r[i2]) or 0))})."
                )
            if p1.days != p2.days:
                facts.append(f"Les deux périodes n'ont pas la même durée ({p1.days} jours contre {p2.days}).")
            return facts
        facts.append(
            f"Sur les {len(rows)} {plan.dim.plural} affichés : {fmt(a)} {m.unit} ({n1}) contre {fmt(b)} ({n2}), "
            f"{_move(_pct_change(a, b))}."
        )
        if p1.days != p2.days and m.additive:
            facts.append(
                f"Par jour : {fmt(a / p1.days)} contre {fmt(b / p2.days)}, {_move(_pct_change(a / p1.days, b / p2.days))} "
                f"({p1.days} jours contre {p2.days} : c'est la comparaison juste)."
            )
        total = b - a
        for r in rows[:3]:
            x, y = _num(r[i1]) or 0.0, _num(r[i2]) or 0.0
            share = f", soit {fmt(abs((y - x) / total * 100), pct=True)} % de l'écart total" if total else ""
            facts.append(f"{r[0]} : {fmt(x)} → {fmt(y)} ({_signed(_pct_change(x, y))}){share}.")
        return facts
    return facts


def preview_rows(
    plan: AnalysisPlan | None, columns: Sequence[str], rows: Sequence[Sequence[Any]], max_rows: int = 30
) -> tuple[list[Sequence[Any]], str]:
    """Aperçu du résultat pour le LLM : début ET fin d'une longue série (jamais seulement le début)."""
    if len(rows) <= max_rows:
        return list(rows), f"{len(rows)} ligne(s), toutes affichées"
    half = max_rows // 2
    return list(rows[:half]) + list(rows[-half:]), (
        f"{len(rows)} lignes au total ; aperçu = les {half} premières et les {half} dernières. "
        "Les faits calculés portent sur TOUTES les lignes."
    )
