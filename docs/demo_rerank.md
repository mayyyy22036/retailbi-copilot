# Démo séance 3 — avant / après reranking

Généré le 2026-12-16 avec `scripts/demo_rerank.py`. Embeddings : `BAAI/bge-m3`. Reranker : `BAAI/bge-reranker-base` (10 candidats). Questions évaluées : 13 (hors questions « hors corpus »).

Une question est réussie quand un des chunks de référence (`ground_truth_contexts`) est dans le Top-5.

## Comparaison des trois systèmes

| Système | Hit@1 | Recall@5 | MRR@5 |
| --- | ---: | ---: | ---: |
| Dense seul | 100% | 100% | 1.00 |
| Hybride RRF | 100% | 100% | 1.00 |
| Hybride + reranker | 100% | 100% | 1.00 |

## Latence médiane par étape (ms)

| Étape | Médiane (ms) |
| --- | ---: |
| encode_ms | 288.8 |
| dense_ms | 28.1 |
| sparse_ms | 0.3 |
| rrf_ms | 0.1 |
| rerank_ms | 2438.1 |
| retrieval_ms | 2757.7 |

## Rang de la première bonne réponse par question (✗ = absente du Top-5)

| Question | Type | Dense | RRF | Reranker |
| --- | --- | :-: | :-: | :-: |
| g01 — À quoi sert la colonne perceived_colour_master_name ? | piege_lexical | 1 | 1 | 1 |
| g02 — Que contient la colonne sales_channel_id ? | piege_lexical | 1 | 1 | 1 |
| g03 — Peut-on utiliser la colonne FN de la table customers dans une réponse ? | piege_lexical | 1 | 1 | 1 |
| g04 — Que signifie is_synthetic = true ? | piege_lexical | 1 | 1 | 1 |
| g05 — Quelle est la formule du WAPE ? | piege_lexical | 1 | 1 | 1 |
| g08 — Quelle colonne faut-il utiliser pour analyser les tendances de couleur des vêtements ? | factuel | 1 | 1 | 1 |
| g09 — Comment calculer le panier moyen alors que le jeu n'a pas de numéro de commande ? | factuel | 1 | 1 | 1 |
| g10 — Les montants de ventes sont-ils exprimés en euros ? | factuel | 1 | 1 | 1 |
| g11 — Peut-on afficher l'âge et le code postal d'un client donné ? | factuel | 1 | 1 | 1 |
| g12 — Comment calculer « les 8 dernières semaines » alors que les données s'arrêtent en 2020 ? | factuel | 1 | 1 | 1 |
| g13 — Peut-on calculer la marge brute par article ? | factuel | 1 | 1 | 1 |
| g14 — Quelle formule donne la part du stock qui a été vendue ? | factuel | 1 | 1 | 1 |
| g15 — Quelles règles une requête SQL générée doit-elle respecter ? | factuel | 1 | 1 | 1 |

## Cas pour l'audit

Aucune question où le reranker corrige un mauvais premier rang de la recherche dense sur ce golden. À dire tel quel à l'audit : le dense était déjà bon, ou le reranker n'a pas aidé.

## Requêtes pièges (identifiants exacts)

### g01 — À quoi sert la colonne perceived_colour_master_name ?

| Rang | Chunk (dense seul) | Score cosinus | Chunk (après reranker) | Score Cross-Encoder |
| :-: | :--- | :-: | :--- | :-: |
| 1 | dictionnaire_donnees-s04-row14 | 0.681 | dictionnaire_donnees-s04-row14 | 0.865 |
| 2 | dictionnaire_donnees-s04-row13 | 0.666 | dictionnaire_donnees-s04-row13 | 0.434 |
| 3 | dictionnaire_donnees-s04-row12 | 0.609 | dictionnaire_donnees-s04-row10 | 0.015 |
| 4 | dictionnaire_donnees-s04-row11 | 0.600 | dictionnaire_donnees-s04-row12 | 0.015 |
| 5 | dictionnaire_donnees-s04-row10 | 0.502 | dictionnaire_donnees-s04-row11 | 0.006 |

### g02 — Que contient la colonne sales_channel_id ?

| Rang | Chunk (dense seul) | Score cosinus | Chunk (après reranker) | Score Cross-Encoder |
| :-: | :--- | :-: | :--- | :-: |
| 1 | dictionnaire_donnees-s03-row05 | 0.654 | dictionnaire_donnees-s03-row05 | 0.892 |
| 2 | dictionnaire_donnees-s03-row02 | 0.565 | dictionnaire_donnees-s05-row01 | 0.382 |
| 3 | dictionnaire_donnees-s03-row03 | 0.554 | dictionnaire_donnees-s03-row02 | 0.123 |
| 4 | dictionnaire_donnees-s05-row01 | 0.550 | dictionnaire_donnees-s03-row03 | 0.013 |
| 5 | dictionnaire_donnees-s07-c01 | 0.528 | dictionnaire_donnees-s04-row01 | 0.012 |

### g03 — Peut-on utiliser la colonne FN de la table customers dans une réponse ?

| Rang | Chunk (dense seul) | Score cosinus | Chunk (après reranker) | Score Cross-Encoder |
| :-: | :--- | :-: | :--- | :-: |
| 1 | dictionnaire_donnees-s05-row02 | 0.664 | dictionnaire_donnees-s05-row02 | 0.623 |
| 2 | dictionnaire_donnees-s05-row06 | 0.596 | dictionnaire_donnees-s05-row06 | 0.130 |
| 3 | dictionnaire_donnees-s05-row05 | 0.585 | dictionnaire_donnees-s05-row01 | 0.044 |
| 4 | dictionnaire_donnees-s05-row01 | 0.581 | dictionnaire_donnees-s05-row05 | 0.028 |
| 5 | dictionnaire_donnees-s03-row02 | 0.551 | dictionnaire_donnees-s05-row03 | 0.026 |

### g04 — Que signifie is_synthetic = true ?

| Rang | Chunk (dense seul) | Score cosinus | Chunk (après reranker) | Score Cross-Encoder |
| :-: | :--- | :-: | :--- | :-: |
| 1 | dictionnaire_donnees-s08-c01 | 0.640 | regles_metier-s04-c01 | 0.907 |
| 2 | regles_metier-s04-c01 | 0.627 | dictionnaire_donnees-s08-c01 | 0.823 |
| 3 | dictionnaire_donnees-s02-c01 | 0.498 | dictionnaire_donnees-s02-c01 | 0.341 |
| 4 | dictionnaire_donnees-s06-c01 | 0.418 | glossaire_kpi-s12-c01 | 0.003 |
| 5 | glossaire_kpi-s10-c01 | 0.416 | glossaire_kpi-s13-c01 | 0.001 |

### g05 — Quelle est la formule du WAPE ?

| Rang | Chunk (dense seul) | Score cosinus | Chunk (après reranker) | Score Cross-Encoder |
| :-: | :--- | :-: | :--- | :-: |
| 1 | glossaire_kpi-s17-c01 | 0.496 | glossaire_kpi-s17-c01 | 0.263 |
| 2 | glossaire_kpi-s02-c01 | 0.408 | glossaire_kpi-s03-c01 | 0.009 |
| 3 | glossaire_kpi-s14-c01 | 0.381 | glossaire_kpi-s15-c01 | 0.008 |
| 4 | regles_metier-s03-c01 | 0.363 | glossaire_kpi-s08-c01 | 0.007 |
| 5 | glossaire_kpi-s11-c01 | 0.353 | glossaire_kpi-s11-c01 | 0.006 |

## Limites

- 13 questions : une question vaut environ 8 points de pourcentage. Un écart d'une question n'est pas significatif.
- Le premier appel (chargement des modèles) est exclu des latences. Latences mesurées sur la machine de l'équipe (CPU).
