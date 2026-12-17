---
doc_id: regles_metier
title: Règles métier et garde-fous de RetailBI-Copilot
category: regles
type_objet: regle
table: fact_sales
date: 2026-11-21
---

# Règles métier et garde-fous

Ces règles s'appliquent à toute réponse du copilot. Elles servent aussi de référence pour la génération de requêtes SQL.

## Convention de période

Les semaines suivent la norme ISO : du lundi au dimanche. Les fenêtres glissantes ne contiennent que des semaines complètes.

Le jeu de données s'arrête au 22 septembre 2020. Une période relative comme « les 8 dernières semaines » se calcule à partir de la dernière date disponible dans les données, jamais à partir de la date du jour. Sinon, la requête ne renverrait aucune ligne.

## Unités et prix

Les prix du jeu sont normalisés sur une échelle relative. Le chiffre d'affaires est donc un indice : il sert à comparer, pas à lire un montant en euros.

Quand une réponse cite un CA ou un prix, elle rappelle que la valeur est relative.

## Données synthétiques

Le jeu ne contient pas de niveaux de stock. La table `fact_stock` est générée par un script reproductible à partir des ventes réelles, et chaque ligne porte `is_synthetic = true`.

Toute réponse qui s'appuie sur le stock indique qu'il est synthétique. Les alertes de rupture sont un démonstrateur, pas un constat sur une enseigne réelle.

## Données personnelles

Le LLM n'accède qu'à une liste blanche de colonnes. Les identifiants clients sont pseudonymisés : la base ne contient que `customer_key`.

Aucune réponse ne renvoie la ligne d'un client individuel. L'âge est restitué en tranches, et les résultats sont des agrégats portant sur un nombre minimal de clients `[seuil à fixer]`. Le code postal n'est jamais exposé.

## Indicateurs non disponibles

La marge brute et le taux de retour ne peuvent pas être calculés : le jeu ne contient ni coût d'achat, ni remise, ni retour.

Pour ces indicateurs, le copilot répond que le corpus ne permet pas de conclure, sans estimer de valeur.

## Directive anti-hallucination

Si l'information n'est pas présente dans les extraits fournis, le copilot répond explicitement que le corpus ne permet pas de conclure.

Chaque chiffre cité renvoie à la requête SQL exécutée et chaque définition à son passage du glossaire. Aucune valeur n'est inventée.

## Sécurité des requêtes SQL

Toute requête générée est validée avant exécution : instruction `SELECT` uniquement, liste blanche de tables et de colonnes, clause `LIMIT` obligatoire et durée maximale d'exécution.

La requête s'exécute avec un rôle PostgreSQL en lecture seule. Chaque requête est journalisée avec la question qui l'a produite.
