# Évaluation continue (US-11)

Généré par `scripts/eval_continu.py`. Seuils : execution_accuracy_tolerant ≥ 0.80, faithfulness ≥ 0.80, answer_relevancy ≥ 0.70 ; baisse tolérée 0.05.
Chiffres mesurés sur la machine de l'équipe (golden du dépôt) : aucun n'est recopié ni estimé.

| Date | Commit | Exec. acc. | Exec. acc. tolérante | Faithfulness | Answer relevancy | Context recall | Gain prévision vs naïve (%) | Hausses = référence | Statut |
|---|---|---|---|---|---|---|---|---|---|
| 2026-12-23 11:18 | 90842bc | 0,615 | 1,000 | 1,000 | 0,724 | 1,000 | 12,4 | 6/6 | OK |
| 2026-12-22 16:13 | 90842bc | 0,615 | 1,000 | n/a | n/a | n/a | 13,3 | 6/6 | À VOIR : execution_accuracy = 0.615 < seuil 0.80; la prévision ne bat plus la base naïve à tous les niveaux |
| 2026-12-20 21:07 | 1f78dce | 0,519 | 0,846 | n/a | n/a | n/a | 13,3 | 6/6 | À VOIR : execution_accuracy = 0.519 < seuil 0.80; la prévision ne bat plus la base naïve à tous les niveaux |
| 2026-12-20 20:13 | f2da15c | 0,500 | 0,827 | n/a | n/a | n/a | 13,3 | 6/6 | À VOIR : execution_accuracy = 0.500 < seuil 0.80; la prévision ne bat plus la base naïve à tous les niveaux |
