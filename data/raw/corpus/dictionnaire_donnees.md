---
doc_id: dictionnaire_donnees
title: Dictionnaire de données (schéma retail)
category: dictionnaire
type_objet: colonne
table: fact_sales
date: 2026-12-15
---

# Dictionnaire de données

Ce dictionnaire décrit les tables réellement présentes dans la base PostgreSQL, dans le schéma `retail`. Ce sont les seuls noms de tables et de colonnes à utiliser dans une requête SQL.

Les données viennent du jeu public H&M Personalized Fashion Recommendations ; la correspondance avec les fichiers CSV d'origine est donnée à la fin.

## Vue d'ensemble du modèle

La base suit un modèle en étoile dans le schéma `retail`. La table de faits `fact_sales` est reliée aux dimensions `dim_article`, `dim_customer`, `dim_date` et `dim_channel`. La table `fact_stock` s'y ajoute : elle est synthétique et marquée `is_synthetic = true`.

Le copilote interroge la base avec le rôle `retailbi_reader`, en lecture seule, qui ne voit que le schéma `retail`. Les ventes chargées couvrent 5 % des clients, tirés au hasard avec une graine fixe, sur toute la période du 20 septembre 2018 au 22 septembre 2020 : les volumes sont ceux de cet échantillon, pas ceux de l'enseigne.

## Table fact_sales

La table `fact_sales` est la table de faits. Son grain est un article vendu : une ligne par unité vendue. Il n'y a pas de numéro de commande ; un panier se reconstitue par le couple (`customer_key`, `date_key`).

| Colonne | Type | Description |
| --- | --- | --- |
| `sale_id` | entier | Identifiant technique de la ligne de vente. |
| `date_key` | entier | Jour de la vente au format AAAAMMJJ, clé de jointure avec `dim_date`. |
| `article_id` | entier | Article vendu, clé de jointure avec `dim_article`. |
| `customer_key` | entier | Client pseudonymisé, clé de jointure avec `dim_customer`. Aucun lien avec l'identifiant H&M. |
| `channel_id` | entier | Canal de vente, 1 ou 2, clé de jointure avec `dim_channel`. |
| `quantity` | entier | Toujours 1 : une ligne correspond à une unité vendue. |
| `price` | décimal | Prix normalisé sur une échelle relative, pas un montant en euros. Leur somme est un indice de chiffre d'affaires. |

C'est la table de départ de presque toutes les questions analytiques : volume, indice de chiffre d'affaires, clients actifs, croissance.

## Table dim_article

La table `dim_article` décrit le catalogue : 105 542 articles. Pour connaître les valeurs d'une colonne de catégorie, utiliser `SELECT DISTINCT`.

| Colonne | Type | Description |
| --- | --- | --- |
| `article_id` | entier | Identifiant unique de l'article, clé de jointure avec `fact_sales` et `fact_stock`. |
| `product_code` | entier | Code du produit, partagé par les variantes d'un même modèle. |
| `prod_name` | texte | Nom du produit. Plusieurs articles peuvent porter le même nom. |
| `product_type_name` | texte | Type de produit (par exemple Trousers, Dress, Sweater). |
| `product_group_name` | texte | Groupe de produits, niveau plus large que le type. |
| `graphical_appearance_name` | texte | Aspect graphique du vêtement (uni, rayé, imprimé...). |
| `colour_group_name` | texte | Groupe de couleur, colonne à utiliser pour les tendances de couleur. |
| `perceived_colour_value_name` | texte | Nuance perçue, claire ou foncée. |
| `perceived_colour_master_name` | texte | Couleur dominante perçue de l'article. |
| `department_name` | texte | Département. |
| `index_name` | texte | Index, c'est-à-dire la gamme. |
| `index_group_name` | texte | Groupe d'index, niveau le plus large de la hiérarchie (Ladieswear, Menswear, Divided, Baby/Children, Sport). |
| `section_name` | texte | Section. |
| `garment_group_name` | texte | Groupe de vêtements. |
| `detail_desc` | texte | Description libre de l'article. |

## Table dim_customer

La table `dim_customer` décrit les clients de l'échantillon sous forme pseudonymisée : aucun identifiant H&M, pas de code postal, pas d'âge exact. Elle ne s'utilise que par agrégats.

| Colonne | Type | Description |
| --- | --- | --- |
| `customer_key` | entier | Clé pseudonyme du client, attribuée au chargement. |
| `age_band` | texte | Tranche d'âge : <20, 20-29, 30-39, 40-49, 50-59, 60+ ou inconnu. |
| `club_member_status` | texte | Statut d'adhésion au programme de fidélité, ou inconnu. |
| `fashion_news_frequency` | texte | Fréquence d'envoi de la newsletter mode choisie par le client, ou inconnu. |

## Table dim_date

La table `dim_date` contient un jour par ligne, du lundi précédant la première vente au dimanche suivant la dernière. Elle permet les regroupements par semaine, mois ou saison sans recalculer les dates.

| Colonne | Type | Description |
| --- | --- | --- |
| `date_key` | entier | Date au format AAAAMMJJ, clé de jointure. |
| `full_date` | date | La date. |
| `year` | entier | Année civile. |
| `quarter` | entier | Trimestre, de 1 à 4. |
| `month` | entier | Mois, de 1 à 12. |
| `month_name` | texte | Nom du mois en français. |
| `iso_year` | entier | Année de la semaine ISO. |
| `iso_week` | entier | Numéro de la semaine ISO. |
| `week_start_date` | date | Lundi de la semaine, à utiliser pour les tendances hebdomadaires. |
| `day_of_week` | entier | Jour de la semaine, de 1 (lundi) à 7 (dimanche). |
| `day_name` | texte | Nom du jour en français. |
| `is_weekend` | booléen | Vrai le samedi et le dimanche. |
| `season` | texte | Saison : hiver, printemps, été ou automne. |

## Table dim_channel

La table `dim_channel` décrit les deux canaux de vente. Leur signification n'est pas documentée par H&M : ne jamais les présenter comme boutique ou vente en ligne.

| Colonne | Type | Description |
| --- | --- | --- |
| `channel_id` | entier | Code du canal, 1 ou 2. |
| `channel_code` | texte | Code technique, canal_1 ou canal_2. |
| `channel_label` | texte | Libellé affiché, Canal 1 ou Canal 2. |
| `description` | texte | Rappel que la signification du canal n'est pas documentée. |

## Table fact_stock (synthétique)

La table `fact_stock` donne le stock de début de semaine des 500 articles les plus vendus de l'échantillon. Elle est synthétique : H&M ne fournit pas de stock. Elle est générée par un script reproductible à partir des ventes réelles (prévision sur 4 semaines, couverture cible et bruit aléatoire, graine fixe).

| Colonne | Type | Description |
| --- | --- | --- |
| `date_key` | entier | Lundi de la semaine au format AAAAMMJJ, clé de jointure avec `dim_date`. |
| `article_id` | entier | Article, clé de jointure avec `dim_article`. |
| `stock_units` | entier | Unités en stock en début de semaine. Valeur simulée. |
| `is_synthetic` | booléen | Toujours vrai : la ligne est simulée. |
| `generator_version` | texte | Version du générateur de stock. |
| `seed` | entier | Graine aléatoire du générateur. |

Chaque ligne porte `is_synthetic = true`. Toute réponse qui utilise cette table doit le signaler.

## Correspondance avec les fichiers CSV d'origine

Les fichiers CSV de H&M (`transactions_train`, `articles`, `customers`) ne sont pas interrogeables : leurs colonnes ont été transformées ou écartées au chargement. Ces anciens noms ne doivent jamais apparaître dans une requête SQL.

| Colonne CSV | Fichier | Dans la base |
| --- | --- | --- |
| `t_dat` | transactions_train | Remplacée par `date_key` de `fact_sales`, reliée à `dim_date`. |
| `customer_id` | transactions_train, customers | Identifiant haché, sensible : non chargé, remplacé par `customer_key`. |
| `sales_channel_id` | transactions_train | Devenue `channel_id` de `fact_sales`, entier 1 ou 2, décrit dans `dim_channel`. |
| `price` | transactions_train | Reprise dans `price` de `fact_sales`, toujours normalisée, pas en euros. |
| `FN` | customers | Indicateur binaire non documenté : non chargé, ne jamais l'exposer. |
| `Active` | customers | Indicateur binaire non documenté : non chargé, ne jamais l'exposer. |
| `age` | customers | Âge exact, sensible : non chargé, remplacé par `age_band`. |
| `postal_code` | customers | Code postal haché, sensible : non chargé, jamais exposé. |
| `colour_group_code` | articles | Codes numériques des catégories (`_no`, `_code`, `_id`) non chargés : utiliser les libellés `_name`. |
