Traces : 2 (ok 2, erreurs 0, arrêtées 0) ; taux de réponses servies par le cache : 0,0 %

| Mesure (ms) | p50 | p95 | n |
| --- | ---: | ---: | ---: |
| TTFT, toutes réponses | 6 199 | 8 076 | 2 |
| TTFT, réponses calculées | 6 199 | 8 076 | 2 |
| TTFT, réponses du cache | — | — | 0 |
| Durée totale, toutes réponses | 7 415 | 9 129 | 2 |
| Durée totale, réponses calculées | 7 415 | 9 129 | 2 |
| Étape : recherche dans le cache | 22 | 22 | 1 |
| Étape : embedding de la question | 2 034 | 2 980 | 2 |
| Étape : recherche dense + BM25 + RRF | 48 | 60 | 2 |
| Étape : reranking Cross-Encoder | 2 843 | 3 461 | 2 |
| Étape : génération du SQL (LLM) | — | — | 0 |
| Étape : exécution SQL (PostgreSQL) | 74 | 81 | 2 |
| Étape : rédaction de la réponse (LLM) | 2 181 | 2 211 | 2 |

Jetons (ESTIMÉS, caractères / 4) : entrée 2 521, sortie 463 ; coût estimé 0.0000 $ (prix du .env par million de jetons : entrée 0.0 $, sortie 0.0 $).
Cibles : TTFT < 800 ms -> PAS atteinte (p50) ; durée totale p95 < 3 500 ms -> PAS atteinte.
