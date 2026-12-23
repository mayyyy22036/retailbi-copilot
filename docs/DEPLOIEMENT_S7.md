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

25 ressources (`kubectl kustomize k8s`), toutes valides avec `kubeconform -strict`. Déploiement réel à faire sur
Docker Desktop (GUIDE_S7.md, étape 6) : noter ici la sortie de `kubectl get pods,svc,ingress,hpa -n retailbi`
et la montée du HPA pendant `k8s/load_test.py`.
