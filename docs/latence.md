Traces : 2 (ok 2, erreurs 0, arrêtées 0) ; taux de réponses servies par le cache : 50 %

| Mesure (ms) | p50 | p95 | n |
| --- | ---: | ---: | ---: |
| TTFT, toutes réponses | 2 624 | 4 792 | 2 |
| TTFT, réponses calculées | 5 034 | 5 034 | 1 |
| TTFT, réponses du cache | 214 | 214 | 1 |
| Durée totale, toutes réponses | 3 496 | 6 450 | 2 |
| Durée totale, réponses calculées | 6 778 | 6 778 | 1 |
| Étape : recherche dans le cache | 15 | 16 | 2 |
| Étape : embedding de la question | 1 329 | 1 329 | 1 |
| Étape : recherche dense + BM25 + RRF | 35 | 35 | 1 |
| Étape : reranking Cross-Encoder | 1 042 | 1 042 | 1 |
| Étape : génération du SQL (LLM) | — | — | 0 |
| Étape : exécution SQL (PostgreSQL) | 544 | 544 | 1 |
| Étape : rédaction de la réponse (LLM) | 2 939 | 2 939 | 1 |

Jetons (ESTIMÉS, caractères / 4) : entrée 1 032, sortie 236 ; coût estimé 0.0000 $ (prix du .env par million de jetons : entrée 0.0 $, sortie 0.0 $).
Cibles : TTFT < 800 ms -> PAS atteinte (p50) ; durée totale p95 < 3 500 ms -> PAS atteinte.
