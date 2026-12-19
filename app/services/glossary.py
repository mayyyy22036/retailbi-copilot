"""Glossaire métier : le copilote parle comme une analyste, jamais avec les mots de la base.

Deux usages :
  - ``column_label("colour_group_name")`` -> « Couleur » : libellés des colonnes affichés dans le tableau et
    donnés au LLM (le LLM ne voit plus de noms de colonnes) ;
  - ``humanize(texte)`` : filet de sécurité sur la réponse rédigée (« units » -> « articles vendus »,
    « CA » -> « chiffre d'affaires », « fact_sales » -> « les ventes », « &#39; » -> « ' »).
    ``NaturalStream`` applique ``humanize`` pendant le streaming, sans couper un mot en deux.

Un test vérifie qu'aucun nom de colonne ni de table du schéma ne sort dans une réponse.
"""

from __future__ import annotations

import html
import re

from app.services.schema_catalog import COLUMN_NAMES, TABLE_NAMES

# --------------------------------------------------------------------------- #
# Libellés des colonnes (en-têtes du tableau, aperçu donné au LLM)
# --------------------------------------------------------------------------- #
COLUMN_LABELS: dict[str, str] = {
    # mesures produites par le moteur d'analyse ou le LLM
    "units": "Articles vendus",
    "ca": "Chiffre d'affaires",
    "indice_ca": "Chiffre d'affaires",
    "clients": "Clients",
    "paniers": "Paniers",
    "panier_moyen": "Panier moyen",
    "prix_moyen": "Prix moyen d'un article",
    "articles_par_panier": "Articles par panier",
    "references": "Références vendues",
    "articles": "Articles",
    "ruptures": "Articles en rupture",
    "nb_jours": "Jours de vente",
    "part_pct": "Part (%)",
    "part_units_pct": "Part des articles vendus (%)",
    "part_ca_pct": "Part du chiffre d'affaires (%)",
    "variation_pct": "Variation vs période précédente (%)",
    "evolution_pct": "Évolution (%)",
    "periode": "Période",
    "jour": "Jour",
    "semaine": "Semaine (lundi)",
    "mois": "Mois",
    "trimestre": "Trimestre",
    "annee": "Année",
    "segment": "Segment",
    "recent": "Période récente",
    "avant": "Période précédente",
    # colonnes du schéma
    "sale_id": "Ligne de vente",
    "date_key": "Date",
    "article_id": "Référence article",
    "customer_key": "Client",
    "channel_id": "Canal",
    "quantity": "Quantité",
    "price": "Prix",
    "stock_units": "Stock (unités)",
    "is_synthetic": "Simulé",
    "generator_version": "Version du générateur",
    "seed": "Graine",
    "full_date": "Date",
    "year": "Année",
    "quarter": "Trimestre",
    "month": "Mois",
    "month_name": "Mois",
    "iso_year": "Année (semaines)",
    "iso_week": "Semaine",
    "week_start_date": "Semaine (lundi)",
    "day_of_week": "Jour de la semaine (n°)",
    "day_name": "Jour de la semaine",
    "is_weekend": "Week-end",
    "season": "Saison",
    "product_code": "Code produit",
    "prod_name": "Produit",
    "product_type_name": "Type de produit",
    "product_group_name": "Groupe de produits",
    "graphical_appearance_name": "Motif",
    "colour_group_name": "Couleur",
    "perceived_colour_value_name": "Ton (clair / foncé)",
    "perceived_colour_master_name": "Couleur principale",
    "department_name": "Département",
    "index_name": "Ligne de produits",
    "index_group_name": "Rayon",
    "section_name": "Section",
    "garment_group_name": "Famille de vêtements",
    "detail_desc": "Description",
    "age_band": "Tranche d'âge",
    "club_member_status": "Statut de fidélité",
    "fashion_news_frequency": "Abonnement newsletter",
    "channel_code": "Canal",
    "channel_label": "Canal",
}

# Mots employés DANS une phrase (minuscules, avec article si utile)
_PROSE: dict[str, str] = {
    "units": "articles vendus",
    "indice_ca": "chiffre d'affaires",
    "panier_moyen": "panier moyen",
    "prix_moyen": "prix moyen",
    "articles_par_panier": "articles par panier",
    "part_ca_pct": "part du chiffre d'affaires",
    "part_units_pct": "part des articles vendus",
    "part_pct": "part",
    "variation_pct": "variation",
    "nb_jours": "nombre de jours",
    "date_key": "date",
    "full_date": "date",
    "article_id": "article",
    "customer_key": "client",
    "channel_id": "canal",
    "channel_label": "canal",
    "channel_code": "canal",
    "price": "prix",
    "quantity": "quantité",
    "stock_units": "stock",
    "week_start_date": "semaine",
    "iso_week": "semaine",
    "iso_year": "année",
    "day_name": "jour de la semaine",
    "day_of_week": "jour de la semaine",
    "is_weekend": "week-end",
    "month_name": "mois",
    "prod_name": "produit",
    "product_type_name": "type de produit",
    "product_group_name": "groupe de produits",
    "graphical_appearance_name": "motif",
    "colour_group_name": "couleur",
    "perceived_colour_value_name": "ton",
    "perceived_colour_master_name": "couleur principale",
    "department_name": "département",
    "index_name": "ligne de produits",
    "index_group_name": "rayon",
    "section_name": "section",
    "garment_group_name": "famille de vêtements",
    "detail_desc": "description",
    "age_band": "tranche d'âge",
    "club_member_status": "statut de fidélité",
    "fashion_news_frequency": "abonnement à la newsletter",
    "is_synthetic": "stock simulé",
    "product_code": "produit",
    "sale_id": "vente",
    "year": "année",
    "month": "mois",
    "quarter": "trimestre",
    "season": "saison",
    "generator_version": "version du générateur",
    "seed": "graine",
}
_TABLE_PROSE: dict[str, str] = {
    "fact_sales": "les ventes",
    "fact_stock": "le stock simulé",
    "dim_date": "le calendrier",
    "dim_article": "le catalogue articles",
    "dim_customer": "les clients",
    "dim_channel": "les canaux de vente",
}
# Mots du schéma qui sont aussi des mots français courants : jamais remplacés dans une phrase.
_FRENCH_WORDS = {
    "description",
    "articles",
    "clients",
    "paniers",
    "references",
    "segment",
    "periode",
    "jour",
    "semaine",
    "mois",
    "trimestre",
    "annee",
    "recent",
    "avant",
    "ruptures",
    "ca",
}


def column_label(column: str) -> str:
    """Libellé affichable d'une colonne SQL ; colonnes inconnues : « part_weekend_pct » -> « Part weekend (%) »."""
    key = column.strip().lower()
    if key in COLUMN_LABELS:
        return COLUMN_LABELS[key]
    for suffix, tag in (("_p1", " (P1)"), ("_p2", " (P2)")):
        if key.endswith(suffix):
            return column_label(key[: -len(suffix)]) + tag
    if not re.fullmatch(r"[a-z0-9_]+", key) or "_" not in key:
        return column  # déjà un libellé (« Black », « Articles vendus ») ou un mot simple
    words = key.split("_")
    pct = words[-1] in ("pct", "pourcentage", "percent")
    words = [w for w in words if w not in ("pct", "pourcentage", "percent", "nb")]
    text = " ".join(_PROSE.get(w, w) for w in words).strip() or column
    return text[:1].upper() + text[1:] + (" (%)" if pct else "")


def column_labels(columns: list[str]) -> dict[str, str]:
    return {c: column_label(c) for c in columns}


# --------------------------------------------------------------------------- #
# Réécriture du texte (filet de sécurité sur la réponse du LLM)
# --------------------------------------------------------------------------- #
def _build_rules() -> list[tuple[re.Pattern[str], str]]:
    rules: list[tuple[re.Pattern[str], str]] = [
        (re.compile(r"\bindices? (?:de |du )?(?:CA|chiffre d['’]affaires)\b"), "chiffre d'affaires"),
        (re.compile(r"\bCA\b"), "chiffre d'affaires"),
        (re.compile(r"\bunits\b", re.IGNORECASE), "articles vendus"),
        (re.compile(r"\bunités vendues\b"), "articles vendus"),
        (re.compile(r"\bvia (?:la colonne )?`?date_key`?", re.IGNORECASE), "par la date"),
    ]
    for table, prose in _TABLE_PROSE.items():
        rules.append((re.compile(rf"(?:\b(?:la|une|les) tables? (?:de |des )?)?`?\b{table}\b`?", re.IGNORECASE), prose))
    names = (COLUMN_NAMES | set(_PROSE)) - _FRENCH_WORDS - set(TABLE_NAMES)
    for name in sorted(names, key=len, reverse=True):
        prose = _PROSE.get(name) or column_label(name).lower()
        rules.append(
            (
                re.compile(rf"(?:\b(?:la|les|une|des) colonnes? )?`?\b{re.escape(name)}\b`?", re.IGNORECASE),
                prose,
            )
        )
    # tout autre identifiant snake_case qui resterait (alias inventé par le LLM) : « part_weekend_pct »
    rules.append((re.compile(r"`?\b[a-z]+(?:_[a-z0-9]+)+\b`?"), "__SNAKE__"))
    return rules


_RULES = _build_rules()
_CONTRACTIONS = [
    (re.compile(r"\bà le\b"), "au"),
    (re.compile(r"\bà les\b"), "aux"),
    (re.compile(r"\bde le\b"), "du"),
    (re.compile(r"\bde les\b"), "des"),
    (re.compile(r"\bjoint les ventes à le\b"), "relie les ventes au"),
]


def _snake(match: re.Match[str]) -> str:
    token = match.group(0).strip("`")
    return column_label(token).lower()


def humanize(text: str) -> str:
    """Réponse en langage naturel : entités HTML décodées, noms de colonnes / tables / sigles remplacés."""
    out = html.unescape(text)
    for pattern, repl in _RULES:
        out = pattern.sub(_snake, out) if repl == "__SNAKE__" else pattern.sub(repl, out)
    for pattern, repl in _CONTRACTIONS:
        out = pattern.sub(repl, out)
    return out


def leaked_terms(text: str) -> list[str]:
    """Noms de colonnes ou de tables du schéma encore présents (utilisé par les tests et l'évaluation)."""
    found = []
    for name in sorted((COLUMN_NAMES | TABLE_NAMES | {"units"}) - _FRENCH_WORDS):
        if re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE):
            found.append(name)
    if re.search(r"\bCA\b", text):
        found.append("CA")
    if re.search(r"&#?\w+;", text):
        found.append("entité HTML")
    return found


class NaturalStream:
    """Applique ``humanize`` à un flux de jetons : retient la fin du texte tant qu'un mot peut être incomplet."""

    HOLD = 60  # caractères retenus (plus long que tout motif remplacé)

    def __init__(self) -> None:
        self.raw = ""
        self.sent = 0

    def feed(self, token: str) -> str:
        self.raw += token
        text = humanize(self.raw)
        limit = len(text) - self.HOLD
        if limit <= self.sent:
            return ""
        cut = max(text.rfind(" ", self.sent, limit), text.rfind("\n", self.sent, limit))
        if cut <= self.sent:
            return ""
        out, self.sent = text[self.sent : cut], cut
        return out

    def flush(self) -> str:
        text = humanize(self.raw)
        out, self.sent = text[self.sent :], len(text)
        return out

    @property
    def text(self) -> str:
        return humanize(self.raw)
