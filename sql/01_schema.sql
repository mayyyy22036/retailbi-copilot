-- =====================================================================
-- RetailBI-Copilot : entrepôt en étoile (schéma « retail »)
-- Rejouable : le script de chargement supprime puis recrée ce schéma.
-- Les clés primaires, clés étrangères et index sont ajoutés APRÈS le
-- chargement (02_constraints.sql) : COPY est bien plus rapide sans eux.
-- Aucune donnée personnelle : pas d'identifiant client H&M brut, pas de
-- code postal, âge en tranches.
-- =====================================================================

DROP SCHEMA IF EXISTS retail CASCADE;
CREATE SCHEMA retail;

-- ---------------------------------------------------------------------
-- Dimension date (une ligne par jour de la période des transactions)
-- ---------------------------------------------------------------------
CREATE TABLE retail.dim_date (
    date_key         INTEGER  NOT NULL,   -- AAAAMMJJ, ex. 20200922
    full_date        DATE     NOT NULL,
    year             SMALLINT NOT NULL,
    quarter          SMALLINT NOT NULL,
    month            SMALLINT NOT NULL,
    month_name       TEXT     NOT NULL,
    iso_year         SMALLINT NOT NULL,
    iso_week         SMALLINT NOT NULL,
    week_start_date  DATE     NOT NULL,   -- lundi de la semaine
    day_of_week      SMALLINT NOT NULL,   -- 1 = lundi … 7 = dimanche
    day_name         TEXT     NOT NULL,
    is_weekend       BOOLEAN  NOT NULL,
    season           TEXT     NOT NULL    -- hiver, printemps, été, automne
);

-- ---------------------------------------------------------------------
-- Dimension canal de vente (2 canaux dans H&M)
-- ---------------------------------------------------------------------
CREATE TABLE retail.dim_channel (
    channel_id    SMALLINT NOT NULL,
    channel_code  TEXT     NOT NULL,
    channel_label TEXT     NOT NULL,
    description   TEXT     NOT NULL
);

-- ---------------------------------------------------------------------
-- Dimension article (articles.csv, colonnes utiles à l'analyse)
-- ---------------------------------------------------------------------
CREATE TABLE retail.dim_article (
    article_id                   BIGINT NOT NULL,
    product_code                 BIGINT NOT NULL,
    prod_name                    TEXT,
    product_type_name            TEXT,
    product_group_name           TEXT,
    graphical_appearance_name    TEXT,
    colour_group_name            TEXT,
    perceived_colour_value_name  TEXT,
    perceived_colour_master_name TEXT,
    department_name              TEXT,
    index_name                   TEXT,
    index_group_name             TEXT,
    section_name                 TEXT,
    garment_group_name           TEXT,
    detail_desc                  TEXT
);

-- ---------------------------------------------------------------------
-- Dimension client PSEUDONYMISÉE
--   customer_key : entier sans lien avec l'identifiant H&M
--   pas de code postal, pas d'âge exact, pas de FN / Active
-- ---------------------------------------------------------------------
CREATE TABLE retail.dim_customer (
    customer_key            INTEGER NOT NULL,
    age_band                TEXT    NOT NULL,   -- '<20', '20-29', …, '60+', 'inconnu'
    club_member_status      TEXT    NOT NULL,
    fashion_news_frequency  TEXT    NOT NULL
);

-- ---------------------------------------------------------------------
-- Fait ventes : une ligne = un article vendu (grain H&M)
-- Pas de numéro de commande : un panier = (customer_key, date_key).
-- Prix normalisés par H&M (valeurs relatives, pas des euros).
-- ---------------------------------------------------------------------
CREATE TABLE retail.fact_sales (
    sale_id       BIGINT GENERATED ALWAYS AS IDENTITY,
    date_key      INTEGER       NOT NULL,
    article_id    BIGINT        NOT NULL,
    customer_key  INTEGER       NOT NULL,
    channel_id    SMALLINT      NOT NULL,
    quantity      SMALLINT      NOT NULL DEFAULT 1,
    price         NUMERIC(12,6) NOT NULL
);

-- ---------------------------------------------------------------------
-- Fait stock SYNTHÉTIQUE (H&M ne fournit pas de stock)
-- Photo hebdomadaire (lundi) pour les articles les plus vendus.
-- Généré par scripts/load_star.py avec une graine fixe.
-- ---------------------------------------------------------------------
CREATE TABLE retail.fact_stock (
    date_key           INTEGER  NOT NULL,   -- lundi de la semaine
    article_id         BIGINT   NOT NULL,
    stock_units        INTEGER  NOT NULL,
    is_synthetic       BOOLEAN  NOT NULL DEFAULT TRUE,
    generator_version  TEXT     NOT NULL,
    seed               INTEGER  NOT NULL
);

COMMENT ON SCHEMA retail IS 'Entrepôt en étoile RetailBI-Copilot (données H&M Kaggle, usage académique)';
COMMENT ON TABLE retail.fact_sales  IS 'Une ligne = un article vendu. Panier = (customer_key, date_key). Prix normalisés, pas des euros.';
COMMENT ON TABLE retail.fact_stock  IS 'STOCK SYNTHÉTIQUE : généré, ne provient pas de H&M. Toujours le déclarer.';
COMMENT ON TABLE retail.dim_customer IS 'Clients pseudonymisés : aucun identifiant H&M, pas de code postal, âge en tranches.';
COMMENT ON COLUMN retail.dim_channel.channel_label IS 'Signification des canaux non documentée par H&M.';
