# Benchmark de chunking — Recall@5

Généré le 2026-11-23 avec `scripts/benchmark_chunking.py`.
Modèle d'embeddings : `BAAI/bge-m3`. Questions : 10 (`benchmark_questions.jsonl`). Top-k : 5.

Une question est réussie quand le Top-5 contient un chunk issu d'une section de référence.

## Résultats par configuration

| Configuration | Chunks | Tokens moy. / max | Recall@1 | Recall@5 | MRR@5 | Hasard@5 | Contexte Top-5 (tokens) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Parent-Document 128/1024 | 43 | 69.2 / 124 | 90% | 100% | 0.95 | 25% | 367 |
| Récursif 256 | 15 | 222.2 / 256 | 90% | 100% | 0.95 | 56% | 1193 |
| Récursif 512 | 7 | 453.4 / 504 | 90% | 100% | 0.93 | 84% | 2295 |

## Détail par question (rang de la première bonne section, ✗ = absente du Top-5)

| Question | Parent-Document 128/1024 | Récursif 256 | Récursif 512 |
| --- | ---: | ---: | ---: |
| q01 — Comment obtenir le montant moyen d'un achat alors que le jeu n'a pas de numéro de commande ? | 1 | 2 | 1 |
| q02 — Pendant combien de jours le stock d'un article va-t-il tenir ? | 1 | 1 | 1 |
| q03 — Quelle est la formule pour savoir quelle part du stock a été vendue ? | 1 | 1 | 1 |
| q04 — Peut-on connaître la rentabilité de chaque article ? | 2 | 1 | 3 |
| q05 — Quelle colonne faut-il utiliser pour analyser les couleurs des vêtements ? | 1 | 1 | 1 |
| q06 — Comment interpréter « depuis 8 semaines » sachant que les données s'arrêtent en 2020 ? | 1 | 1 | 1 |
| q07 — Les montants de ventes sont-ils exprimés en euros ? | 1 | 1 | 1 |
| q08 — Peut-on afficher l'âge et le code postal d'un client donné ? | 1 | 1 | 1 |
| q09 — Comment détecter qu'un article se vend de plus en plus ? | 1 | 1 | 1 |
| q10 — Comment juge-t-on si la prévision des ventes est fiable ? | 1 | 1 | 1 |

## Lecture et limites

- **Hasard@5** est la probabilité d'obtenir la bonne section en tirant 5 chunks au hasard. Un Recall@5 n'est probant que s'il dépasse nettement cette valeur : avec peu de gros chunks, le Top-5 couvre déjà une grande part du corpus et le Recall@5 est mécaniquement élevé.
- **Contexte Top-5** est le volume de texte renvoyé par la recherche. De gros chunks renvoient beaucoup plus de contexte au LLM, ce qui coûte en tokens et peut diluer la réponse.
- Avec 10 questions, chaque question vaut 10 points de pourcentage : une différence d'une seule question n'est pas significative.
- Les tailles sont des approximations (un token par mot ou signe de ponctuation), plus basses que celles du tokenizer du modèle.
- Avec un chevauchement, un chunk récursif peut contenir la fin d'une section et le début de la suivante : il compte alors pour les deux.
- Le corpus est petit (quelques dizaines de sections) : refaire la mesure quand le corpus grossit.

## Reproduire

```bash
python scripts/benchmark_chunking.py --embedder BAAI/bge-m3 --out docs/benchmark_chunking.md
```
