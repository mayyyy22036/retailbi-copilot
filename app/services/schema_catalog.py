"""Catalogue du schéma « retail » : source unique pour le prompt du LLM ET la liste blanche de la validation.

Si une colonne est ajoutée dans sql/01_schema.sql, il faut l'ajouter ici (un test vérifie que les deux
correspondent).
"""

from __future__ import annotations

SCHEMA = "retail"

# table -> [(colonne, type, description)]
TABLES: dict[str, list[tuple[str, str, str]]] = {
    "fact_sales": [
        ("sale_id", "bigint", "identifiant technique de la ligne"),
        ("date_key", "integer", "jour de la vente (AAAAMMJJ), clé vers dim_date"),
        ("article_id", "bigint", "article vendu, clé vers dim_article"),
        ("customer_key", "integer", "client pseudonymisé, clé vers dim_customer"),
        ("channel_id", "smallint", "canal de vente (1 ou 2), clé vers dim_channel"),
        ("quantity", "smallint", "toujours 1 : une ligne = un article vendu"),
        ("price", "numeric", "prix NORMALISÉ par H&M (indice relatif, pas des euros)"),
    ],
    "fact_stock": [
        ("date_key", "integer", "lundi de la semaine (AAAAMMJJ), clé vers dim_date"),
        ("article_id", "bigint", "article, clé vers dim_article"),
        ("stock_units", "integer", "unités en stock en début de semaine (SYNTHÉTIQUE)"),
        ("is_synthetic", "boolean", "toujours vrai : stock simulé, pas fourni par H&M"),
        ("generator_version", "text", "version du générateur de stock"),
        ("seed", "integer", "graine du générateur"),
    ],
    "dim_date": [
        ("date_key", "integer", "AAAAMMJJ"),
        ("full_date", "date", "la date"),
        ("year", "smallint", "année"),
        ("quarter", "smallint", "trimestre 1-4"),
        ("month", "smallint", "mois 1-12"),
        ("month_name", "text", "nom du mois en français"),
        ("iso_year", "smallint", "année ISO de la semaine"),
        ("iso_week", "smallint", "numéro de semaine ISO"),
        ("week_start_date", "date", "lundi de la semaine"),
        ("day_of_week", "smallint", "1 = lundi ... 7 = dimanche"),
        ("day_name", "text", "nom du jour en français"),
        ("is_weekend", "boolean", "samedi ou dimanche"),
        ("season", "text", "hiver, printemps, été, automne"),
    ],
    "dim_article": [
        ("article_id", "bigint", "identifiant de l'article"),
        ("product_code", "bigint", "code produit (plusieurs articles par produit)"),
        ("prod_name", "text", "nom du produit"),
        ("product_type_name", "text", "type (Trousers, Dress, Sweater...)"),
        ("product_group_name", "text", "groupe (Garment Upper body, Garment Lower body...)"),
        ("graphical_appearance_name", "text", "motif (Solid, Stripe...)"),
        ("colour_group_name", "text", "couleur (Black, White, Dark Blue...)"),
        ("perceived_colour_value_name", "text", "valeur perçue (Dark, Light...)"),
        ("perceived_colour_master_name", "text", "couleur principale (Black, Blue...)"),
        ("department_name", "text", "département"),
        ("index_name", "text", "index (Ladieswear, Menswear...)"),
        ("index_group_name", "text", "groupe d'index (Ladieswear, Divided, Menswear, Baby/Children, Sport)"),
        ("section_name", "text", "section"),
        ("garment_group_name", "text", "famille de vêtement (Jersey Basic, Knitwear...)"),
        ("detail_desc", "text", "description libre"),
    ],
    "dim_customer": [
        ("customer_key", "integer", "client pseudonymisé"),
        ("age_band", "text", "'<20', '20-29', '30-39', '40-49', '50-59', '60+', 'inconnu'"),
        ("club_member_status", "text", "ACTIVE, PRE-CREATE, LEFT CLUB ou 'inconnu'"),
        ("fashion_news_frequency", "text", "NONE, REGULARLY, MONTHLY ou 'inconnu'"),
    ],
    "dim_channel": [
        ("channel_id", "smallint", "1 ou 2"),
        ("channel_code", "text", "canal_1 ou canal_2"),
        ("channel_label", "text", "Canal 1 ou Canal 2"),
        ("description", "text", "signification non documentée par H&M"),
    ],
}

BUSINESS_RULES = """\
- Une ligne de fact_sales = un article vendu ; unités vendues = count(*) ou sum(quantity).
- Pas de numéro de commande : un panier = un couple (customer_key, date_key).
  Panier moyen (proxy) = sum(price) / count(DISTINCT (customer_key, date_key)).
- price est un indice normalisé par H&M, PAS des euros : parler d'« indice de CA ».
- Marge brute et taux de retour NE SONT PAS calculables (ni coût d'achat ni retours dans les données).
- fact_stock est SYNTHÉTIQUE (500 articles les plus vendus, photo hebdomadaire) : toujours le signaler.
- Les canaux 1 et 2 ne sont pas documentés : ne jamais les appeler « boutique » ou « en ligne ».
- Les ventes portent sur un échantillon de 5 % des clients (2018-09-20 → 2020-09-22).
- Pour « les N dernières semaines », partir de la dernière date de vente :
  (SELECT max(full_date) FROM dim_date d JOIN fact_sales f USING (date_key))."""

TABLE_NAMES: frozenset[str] = frozenset(TABLES)
COLUMN_NAMES: frozenset[str] = frozenset(col for cols in TABLES.values() for col, _, _ in cols)


def schema_prompt() -> str:
    """Description compacte du schéma pour le prompt du LLM."""
    lines = [f"Schéma PostgreSQL « {SCHEMA} » (search_path déjà réglé : écrire les noms de tables sans préfixe)."]
    for table, cols in TABLES.items():
        lines.append(f"\nTable {table} :")
        lines.extend(f"  - {col} ({typ}) : {desc}" for col, typ, desc in cols)
    lines.append("\nRègles métier :\n" + BUSINESS_RULES)
    return "\n".join(lines)
