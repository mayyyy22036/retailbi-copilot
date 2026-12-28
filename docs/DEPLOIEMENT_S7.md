# Déploiement conteneurisé (séance 7) : mesures pour le rapport

Mesures prises le 21/12/2026 dans un bac à sable Linux (4 cœurs, Docker 29), branche `feat/s7-conteneurisation`.
**À re-mesurer sur le PC de démo** (colonne de droite) : les poids réels de TEI n'étaient pas joignables ici.

## Images

| Image | Base | Taille compressée (registre) | Taille sur disque | UID | Chez nous |
| --- | --- | ---: | ---: | ---: | --- |
| `retailbi-backend:slim` (cible par défaut) | python:3.11-alpine | 68 Mo | 284 Mo | 10001 | |
| `retailbi-frontend` (Next.js standalone) | node:20-alpine | 53 Mo | 225 Mo | 10001 | |
| `retailbi-backend:full` (repli, torch CPU) | python:3.11-slim | non construite ici | ~1,5 Go estimé | 10001 | |

Ce qui fait la différence pour l'API : pas de torch ni de sentence-transformers (modèles servis par TEI), base Alpine
avec roues musllinux précompilées, suppression de `grpcio-tools` (génération de code seulement), des tests embarqués
des paquets, des stubs et du bytecode (`__pycache__`, ~50 Mo). Premier essai en Debian slim avec les mêmes
dépendances : 392 Mo, au-dessus du seuil.

## Pile docker-compose.prod.yml

| Mesure | Bac à sable | Chez nous |
| --- | ---: | --- |
| Services `healthy` | 7 / 7 | |
| Démarrage de l'API jusqu'à `/ready` = 200 (volumes déjà remplis, modèles déjà en cache) | 14 s | |
| Mémoire de l'API au repos | 150 Mo | |
| Test de charge sans LLM, 20 clients, 10 s (`k8s/load_test.py`) | 192 req/s, p50 36 ms, p95 305 ms, 0 erreur | |
| Mémoire TEI bge-m3 / reranker | non mesuré (faux serveur ici) | |
| Parité TEI / sentence-transformers (`scripts/check_tei_parity.py`) | non mesuré | |
| TTFT et latences par composant (`scripts/latency_report.py`) | non mesuré | |

## Kubernetes

25 ressources (`kubectl kustomize k8s/complet`), toutes valides avec `kubeconform -strict`.

Déploiement réel le 28/12/2026 : variante `k8s/complet`, cluster kind à un nœud (Kubernetes 1.37, 4 cœurs, 16 Go)
dans GitHub Codespaces, car nos PC n'ont que 8 Go de RAM.

| Mesure | Résultat |
| --- | --- |
| Pods `Ready` | 9 / 9 (API 2, frontend 2, PostgreSQL, Qdrant, Redis, embedder, reranker) |
| Données | 1 568 256 ventes, 104 passages dans Qdrant |
| `/ready` à travers l'Ingress | 200 en 15 à 41 ms |
| Charge sans LLM, 60 clients, 180 s (`k8s/load_test.py`) | 23 913 requêtes (133/s), 0 erreur, p50 311 ms, p95 1 322 ms |
| HPA (cible 70 % de CPU) | de 2 à 7 pods demandés : 5 Running, 2 Pending (CPU du nœud entièrement réservé), puis retour à 2 |
| Résilience : suppression simultanée des 2 pods API | de nouveau prêts en 15,5 s |
| Arrêt puis redémarrage de la machine | 9 / 9 pods prêts, 1 568 256 ventes toujours présentes |
| Premier mot du chatbot (1 essai, modèles sur CPU) | 5,0 s |

Limites : un seul nœud, donc pas de tolérance à une panne de la machine ; le test de charge n'appelle pas le LLM.
Après une ingestion, relancer l'API (`kubectl rollout restart deploy/backend -n retailbi`) : l'index BM25 est
construit au démarrage des pods.
