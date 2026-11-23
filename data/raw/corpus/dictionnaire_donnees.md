---
doc_id: dictionnaire_donnees
title: Dictionnaire de données du jeu H&M et du modèle décisionnel
category: dictionnaire
type_objet: colonne
table: transactions_train
date: 2026-11-21
---

# Dictionnaire de données

Les trois tables sources viennent du jeu public H&M Personalized Fashion Recommendations. Les noms de colonnes suivent sa description publique : ils sont à vérifier avec `scripts/check_dictionary.py` sur les fichiers téléchargés. Les tables du modèle en étoile sont le modèle cible, défini en séance 4.

## Vue d'ensemble du modèle

Le jeu brut contient trois tables : `transactions_train` (les achats), `articles` (le catalogue) et `customers` (les clients). Il est organisé en modèle en étoile : la table de faits `fact_sales` est reliée aux dimensions `dim_article`, `dim_customer`, `dim_date` et `dim_channel`.

Une table `fact_stock` s'ajoute au modèle. Elle est synthétique : elle est générée à partir des ventes réelles et marquée `is_synthetic = true`.

## Table transactions_train

La table `transactions_train` contient une ligne par unité vendue, entre le 20 septembre 2018 et le 22 septembre 2020.

| Colonne | Type | Description |
| --- | --- | --- |
| `t_dat` | date | Date de la transaction. |
| `customer_id` | texte | Identifiant haché du client. Donnée sensible, jamais renvoyée ligne à ligne. |
| `article_id` | texte | Identifiant de l'article acheté, lié à la table `articles`. |
| `price` | décimal | Prix normalisé sur une échelle relative, pas un montant en euros. |
| `sales_channel_id` | entier | Canal de vente, codé par deux valeurs. |

Il n'y a ni identifiant de commande ni quantité : une ligne correspond à une unité vendue. Plusieurs lignes identiques signifient plusieurs achats du même article.

## Table articles

La table `articles` décrit le catalogue : environ 105 500 articles, avec 25 colonnes de description. Pour connaître les valeurs d'une colonne de catégorie, utiliser `SELECT DISTINCT`.

| Colonne | Type | Description |
| --- | --- | --- |
| `article_id` | texte | Identifiant unique de l'article, clé de jointure avec `transactions_train`. |
| `product_code` | texte | Code du produit, partagé par les variantes d'un même modèle. |
| `prod_name` | texte | Nom du produit. |
| `product_type_no` | entier | Code du type de produit. |
| `product_type_name` | texte | Libellé du type de produit. |
| `product_group_name` | texte | Groupe de produits, niveau plus large que le type. |
| `graphical_appearance_no` | entier | Code de l'aspect graphique du vêtement. |
| `graphical_appearance_name` | texte | Libellé de l'aspect graphique. |
| `colour_group_code` | entier | Code du groupe de couleur. |
| `colour_group_name` | texte | Libellé du groupe de couleur, colonne à utiliser pour les tendances de couleur. |
| `perceived_colour_value_id` | entier | Code de la nuance perçue (clair ou foncé). |
| `perceived_colour_value_name` | texte | Libellé de la nuance perçue. |
| `perceived_colour_master_id` | entier | Code de la couleur dominante perçue. |
| `perceived_colour_master_name` | texte | Libellé de la couleur dominante perçue. |
| `department_no` | entier | Code du département. |
| `department_name` | texte | Libellé du département. |
| `index_code` | texte | Code de l'index (gamme). |
| `index_name` | texte | Libellé de l'index. |
| `index_group_no` | entier | Code du groupe d'index. |
| `index_group_name` | texte | Libellé du groupe d'index, niveau le plus large de la hiérarchie. |
| `section_no` | entier | Code de la section. |
| `section_name` | texte | Libellé de la section. |
| `garment_group_no` | entier | Code du groupe de vêtements. |
| `garment_group_name` | texte | Libellé du groupe de vêtements. |
| `detail_desc` | texte | Description libre de l'article. |

## Table customers

La table `customers` décrit environ 1,37 million de clients. Elle contient des données potentiellement personnelles : le LLM n'y accède que par agrégats.

| Colonne | Type | Description |
| --- | --- | --- |
| `customer_id` | texte | Identifiant haché du client, clé de jointure avec `transactions_train`. Sensible. |
| `FN` | décimal | Indicateur binaire dont la signification n'est pas documentée. Ne pas l'exposer. |
| `Active` | décimal | Indicateur binaire dont la signification n'est pas documentée. Ne pas l'exposer. |
| `club_member_status` | texte | Statut d'adhésion au programme de fidélité. |
| `fashion_news_frequency` | texte | Fréquence d'envoi de la newsletter mode choisie par le client. |
| `age` | entier | Âge du client. Sensible : à restituer en tranches. |
| `postal_code` | texte | Code postal haché. Sensible, jamais exposé. |

## Table fact_sales

La table `fact_sales` est la table de faits du modèle en étoile. Son grain est une unité vendue. Elle reprend les lignes de `transactions_train` et porte des clés vers les dimensions : article, client, date et canal.

C'est la table de départ de presque toutes les questions analytiques : chiffre d'affaires, volume, clients actifs, croissance.

## Dimensions du modèle en étoile

`dim_article` reprend le catalogue et sa hiérarchie : type de produit, groupe de produit, couleur, gamme, département. `dim_customer` reprend les clients, limitée aux colonnes autorisées. `dim_channel` décrit les canaux de vente.

`dim_date` contient la date, la semaine ISO, le mois, le trimestre et l'année. Elle permet les regroupements par semaine ou par mois sans recalculer les dates.

## Table fact_stock (synthétique)

La table `fact_stock` donne le niveau de stock par article et par semaine. Elle est synthétique : générée par un script reproductible à partir des ventes réelles, avec stock initial, réapprovisionnement périodique et bruit aléatoire.

Chaque ligne porte `is_synthetic = true`. Toute réponse qui utilise cette table doit le signaler.
