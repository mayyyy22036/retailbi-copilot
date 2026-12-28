# Séance 7 : conteneurisation, Kubernetes et soutenance

Branche : `feat/s7-conteneurisation` (1 commit sur `main` 67dc430). Commandes écrites pour **PowerShell** (Windows), à lancer depuis la racine du dépôt.

## 0. Ce que la séance demande, et où c'est dans le dépôt

| Exigence (grille, critère 4 sur 6 points) | Fichier | Vérifié ici |
| --- | --- | --- |
| Dockerfile multi-stage, image API < 350 Mo | `Dockerfile.backend` | oui : 68 Mo compressée, 284 Mo sur disque |
| Exécution rootless, UID 10001 | `Dockerfile.backend`, `Dockerfile.frontend` | oui : `id -u` = 10001 dans les 2 images |
| Compose de production avec sondes de santé | `docker-compose.prod.yml` | oui : 7 services `healthy`, flux SSE de bout en bout |
| Option d'excellence : Kubernetes (Ingress, Services, HPA) | `k8s/` | 25 ressources valides (kubeconform strict) ; **déployé et testé le 28/12/2026** sur un cluster kind (variante `k8s/complet`, mesures dans `docs/DEPLOIEMENT_S7.md`) |

### Le choix principal : les modèles sortent de l'API

Avec torch et sentence-transformers, l'image de l'API pèse environ 1,5 Go : impossible de passer sous 350 Mo. bge-m3 et bge-reranker-base tournent donc dans deux conteneurs **Text Embeddings Inference** (TEI, le serveur d'inférence de Hugging Face, en Rust) : `embedder` et `reranker`. L'API les appelle en HTTP (`TeiEmbedder`, `TeiReranker`, activés par `EMBEDDING_SERVICE_URL` et `RERANKER_SERVICE_URL`). Conséquences à dire au jury :

- image API de 284 Mo (Alpine, aucune bibliothèque de calcul lourde), démarrage en 14 s ici ;
- l'API se réplique (HPA) sans recharger 3 Go de modèles par pod ; les modèles se dimensionnent à part ;
- mêmes modèles, même pooling, même normalisation : la collection Qdrant et la calibration de confiance restent valables. **À prouver chez vous** avec `scripts/check_tei_parity.py` (étape 3), c'est la règle « anti-vibe-check ».
- sans les variables, rien ne change : en développement l'API charge toujours les modèles elle-même.

### Fichiers

| Fichier | Rôle |
| --- | --- |
| `Dockerfile.backend` | cible `runtime` (défaut, Alpine, < 350 Mo) et cible `runtime-full` (repli avec torch) |
| `Dockerfile.frontend` | Next.js en sortie `standalone`, 3 étapes, UID 10001 |
| `docker-compose.prod.yml` | 7 services : qdrant, db, redis, embedder, reranker, backend, frontend |
| `docker-compose.prod.full.yml` | repli : API avec modèles intégrés, sans TEI |
| `app/main.py` | nouvelle sonde `GET /ready` (503 tant que PostgreSQL, Qdrant et le moteur RAG ne sont pas prêts) |
| `src/rag_core/embeddings.py`, `app/services/rag_engine.py` | clients `TeiEmbedder`, `TeiReranker` |
| `k8s/base/` | Namespace, ConfigMap, StatefulSets db et qdrant, Deployments, Services, Ingress, HPA, PDB, NetworkPolicy |
| `k8s/complet/` | base + HPA 2 à 8 pods + 2 frontends, tout dans le cluster, modèles TEI compris (variante testée) |
| `k8s/standard/` | comme `complet`, mais modèles TEI laissés dans `docker-compose.prod.yml` (manifestes valides, non déployée) |
| `k8s/make_secret.py` | crée le Secret Kubernetes depuis `.env` (rien n'est écrit sur le disque) |
| `k8s/seed_cluster.py` | copie la base et la collection Qdrant du compose vers le cluster |
| `k8s/load_test.py` | test de charge sans LLM (répétition, démo du HPA) |
| `scripts/check_tei_parity.py` | preuve chiffrée TEI = sentence-transformers |
| `tests/test_s7_deploiement.py` | 12 tests (clients TEI simulés, `/ready`, Secret, CORS) |
| `.github/workflows/ci.yml` | 6e job : construit les images, vérifie < 350 Mo et UID 10001, valide les manifestes |

## 1. Récupérer la branche

```powershell
git switch main
git pull
git fetch C:\chemin\vers\s7_conteneurisation.bundle feat/s7-conteneurisation:feat/s7-conteneurisation
git switch feat/s7-conteneurisation
```

(Ou `git am C:\chemin\vers\0001-*.patch` sur une branche créée depuis `main`.)

Ajoutez à votre `.env` les 3 lignes de la fin de `.env.example` (section « Séance 7 »). `EMBEDDING_SERVICE_URL` et `RERANKER_SERVICE_URL` restent **vides** dans `.env` : le compose et Kubernetes les remplissent eux-mêmes.

## 2. Docker Desktop : mémoire

TEI charge bge-m3 (~2,3 Go de poids) et le reranker (~1,1 Go), avec des pics au chargement. Avec WSL 2, Docker ne prend par défaut que la moitié de la RAM du PC (`docker info | Select-String Memory`) : à 7,6 Go c'est juste. Sur un PC de 16 Go, donner plus de mémoire à WSL : créer `C:\Users\<vous>\.wslconfig` avec

```ini
[wsl2]
memory=11GB
```

puis `wsl --shutdown` et relancer Docker Desktop. Le reranker attend que l'embedder soit prêt pour démarrer, afin que les deux pics ne s'additionnent pas.

## 3. Pile de production en local (Docker Compose)

```powershell
# 1. Arrêter la pile de développement SANS -v (les volumes contiennent la base et Qdrant déjà chargés)
docker compose down
docker compose -f docker-compose.redis.yml down

# 2. Construire et lancer les 7 services
docker compose -f docker-compose.prod.yml up --build -d

# 3. Suivre le démarrage (premier lancement : TEI télécharge ~3,4 Go de poids, 5 à 15 min)
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs -f embedder
```

Le compose garde le nom de projet `fashionbi` et les mêmes noms de volumes que `docker-compose.yml` : **la base en étoile, le rôle lecture seule et la collection Qdrant existants sont réutilisés**, rien à recharger.

Quand tout est `Up (healthy)` :

- interface : http://localhost:3000 (pas 127.0.0.1, à cause du CORS)
- Swagger : http://localhost:8000/docs
- disponibilité : http://localhost:8000/ready doit afficher `"status":"ok"` et `"rag_loaded":true`

Vérifications à faire une fois (et à noter dans le rapport) :

```powershell
# Taille et utilisateur des images (sous 350 Mo, UID 10001)
docker images retailbi-*
docker run --rm --entrypoint id retailbi-backend:slim -u

# Preuve que TEI donne les mêmes résultats que sentence-transformers (venv du projet, modèles locaux)
python scripts\check_tei_parity.py --markdown docs\parite_tei.md

# Test de charge sans LLM (aucun quota consommé)
python k8s\load_test.py --duration 30

# Latences par composant avec l'API conteneurisée : poser 5 ou 6 questions dans l'UI, puis
docker compose -f docker-compose.prod.yml cp backend:/srv/logs/traces.jsonl logs\traces_prod.jsonl
python scripts\latency_report.py --file logs\traces_prod.jsonl --markdown docs\latence_prod.md
```

Si `check_tei_parity.py` affiche « ÉCART » : ré-ingérer avec TEI (`$env:EMBEDDING_SERVICE_URL="http://127.0.0.1:8081"; python scripts\ingest.py --recreate`), puis relancer `scripts\demo_rerank.py` et l'évaluation pour re-mesurer. TEI tronque les textes à 512 jetons pour le reranker, comme `RERANKER_MAX_LENGTH=512`.

Les scripts du PC (ingest, eval_continu, check_star) marchent toujours : PostgreSQL reste sur `127.0.0.1:5433`, Qdrant sur `127.0.0.1:6333`, et TEI est publié sur `127.0.0.1:8081` (embedder) et `127.0.0.1:8082` (reranker).

Sécurité de la pile, à citer : ports publiés sur 127.0.0.1 uniquement, aucun mot de passe dans les fichiers (tout vient de `.env`), `no-new-privileges`, toutes les capacités Linux retirées (`cap_drop: ALL`), système de fichiers de l'API en **lecture seule** (seuls `/srv/logs` et `/tmp` sont inscriptibles), limites mémoire par service, journaux plafonnés à 30 Mo.

## 4. Sondes de santé : qui fait quoi

| Sonde | Répond | Sert à |
| --- | --- | --- |
| `GET /health` | toujours 200 tant que le processus vit ; détail `postgres`, `qdrant`, `rag_loaded` | liveness Kubernetes (redémarrer un processus bloqué) |
| `GET /ready` | 200 seulement si PostgreSQL, Qdrant et le moteur RAG sont prêts, sinon 503 | healthcheck Docker, readiness Kubernetes (ne pas envoyer de trafic) |

Si le moteur n'a pas pu se charger au démarrage (Qdrant pas encore prêt), `/ready` relance le chargement en tâche de fond : le service se rétablit seul, sans redémarrage.

## 5. Repli si TEI ne démarre pas (le jour J)

```powershell
docker compose -f docker-compose.prod.yml -f docker-compose.prod.full.yml up --build -d
```

L'API charge alors bge-m3 et le reranker elle-même (image `retailbi-backend:full`, ~1,5 Go, premier démarrage long). Le critère « < 350 Mo » ne vaut que pour l'image slim : gardez la pile TEI pour la soutenance si elle marche.

## 6. Kubernetes avec Docker Desktop (option d'excellence)

### 6.1 Préparer le cluster (une fois)

1. Docker Desktop, *Settings > Kubernetes* : cocher **Enable Kubernetes**, choisir **Kubeadm** (avec kubeadm, les images construites par `docker build` sont visibles du cluster ; avec kind, elles ne le sont pas). *Apply & restart*, attendre le voyant vert.
2. Dans PowerShell :

```powershell
kubectl config use-context docker-desktop
kubectl get nodes                       # 1 nœud Ready

# Contrôleur Ingress (ingress-nginx) et metrics-server (nécessaire au HPA)
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.15.1/deploy/static/provider/cloud/deploy.yaml
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.9.2/components.yaml
# Docker Desktop : le kubelet a un certificat auto-signé
kubectl patch deployment metrics-server -n kube-system --type json --patch-file k8s\addons\metrics-server-insecure-tls.json
kubectl -n ingress-nginx wait --for=condition=Ready pod -l app.kubernetes.io/component=controller --timeout=180s
```

### 6.2 Construire les images pour le cluster

```powershell
docker build -f Dockerfile.backend -t retailbi-backend:slim .
# Le navigateur joindra l'API via l'Ingress : adresse figée au build
docker build -f Dockerfile.frontend --build-arg NEXT_PUBLIC_API_URL=http://api.retailbi.localhost -t retailbi-frontend:k8s .
```

### 6.3 Déployer

```powershell
kubectl apply -f k8s\base\00-namespace.yaml
python k8s\make_secret.py | kubectl apply -f -      # Secret depuis .env, jamais écrit sur le disque
kubectl apply -k k8s\complet
kubectl get pods -n retailbi -w                     # Ctrl+C quand tout est Running (TEI : 5 à 15 min la 1re fois)
```

`backend` reste `0/1` (pas prêt) tant que la base et Qdrant du cluster sont vides : c'est la readiness qui fait son travail.

### 6.4 Copier les données (une fois)

La pile compose doit tourner (étape 3), pour servir de source :

```powershell
kubectl wait -n retailbi --for=condition=Ready pod/db-0 pod/qdrant-0 --timeout=300s
python k8s\seed_cluster.py
```

Le script crée le rôle lecture seule dans le cluster, envoie la base en flux direct (`pg_dump` vers `pg_restore`, sans fichier ni mot de passe en ligne de commande), puis copie la collection Qdrant par instantané (mêmes `chunk_id`, le golden reste aligné). Les pods `backend` passent à `1/1` seuls en moins d'une minute.

### 6.5 Ouvrir

- interface : http://retailbi.localhost
- API : http://api.retailbi.localhost/docs

`*.localhost` pointe vers votre PC sans toucher au fichier hosts (Chrome, Edge, Firefox). Sinon, ajouter `127.0.0.1 retailbi.localhost api.retailbi.localhost` dans `C:\Windows\System32\drivers\etc\hosts` (bloc-notes en administrateur).

Pour libérer de la mémoire pendant les essais Kubernetes, la pile compose peut s'arrêter après l'étape 6.4 : `docker compose -f docker-compose.prod.yml stop`.

### 6.6 Ce que montrent les manifestes (à dire au jury)

- **StatefulSet** pour PostgreSQL et Qdrant : identité stable (`db-0`) et un volume persistant par pod ; **Deployment** pour ce qui est sans état (API, frontend, Redis, TEI).
- **Secret** séparé de la **ConfigMap** ; dans l'API, la ConfigMap est lue en dernier et remplace les adresses `127.0.0.1` du `.env` par les noms de Services.
- API : 2 répliques minimum, mise à jour sans coupure (`maxUnavailable: 0`), `startupProbe` + `livenessProbe` (`/health`) + `readinessProbe` (`/ready`), `preStop` + arrêt gracieux de 20 s pour laisser finir les flux SSE, `PodDisruptionBudget`.
- Sécurité : `runAsNonRoot`, UID 10001, `readOnlyRootFilesystem`, capacités retirées, `seccompProfile: RuntimeDefault`, pas de jeton d'API Kubernetes monté, Pod Security « baseline » imposée au namespace, **NetworkPolicy** (la base, Qdrant, Redis et TEI n'acceptent que l'API ; Docker Desktop ne les applique pas, un CNI comme Calico ou Cilium oui).
- **HPA** : 2 à 8 pods API (variantes `complet` et `standard` ; 2 à 6 dans `base`) sur 70 % de CPU, montée rapide, descente lissée sur 2 min.
- **Ingress** : `proxy-buffering: off` et délais de 3 600 s, indispensables au SSE (sinon les jetons arrivent par paquets) ; affinité par conversation (`upstream-hash-by` sur l'en-tête `X-Session-Id` envoyé par le frontend), parce que la mémoire des relances vit dans le processus de l'API.

### 6.7 Démo Kubernetes (2 minutes)

```powershell
kubectl get pods,svc,ingress,hpa -n retailbi

# Autoscaling : charge sans LLM dans un terminal, HPA observé dans un autre
python k8s\load_test.py --url http://api.retailbi.localhost --concurrency 60 --duration 180
kubectl get hpa backend -n retailbi -w

# Résilience : on tue un pod API, le Service bascule sur l'autre, Kubernetes en recrée un
kubectl delete pod -n retailbi -l app=backend --wait=false
kubectl get pods -n retailbi -l app=backend -w
```

Si le HPA ne monte pas avec `/health` (route très légère), augmenter `--concurrency`. `kubectl top pods -n retailbi` doit afficher des chiffres (sinon metrics-server n'est pas prêt).

Tout supprimer : `kubectl delete namespace retailbi` (les volumes du cluster partent avec, pas ceux du compose).

## 7. Commit, PR et CI

```powershell
git push -u origin feat/s7-conteneurisation
```

Ouvrir la PR vers `main`. La CI a maintenant 6 jobs : le 6e construit les deux images, échoue si une image dépasse 350 Mo ou ne tourne pas en UID 10001, vérifie que l'API importe tout **sans torch**, et valide les manifestes avec kubeconform. Le résumé du job affiche les tailles : capture d'écran pour le rapport.

## 8. Soutenance

### Checklist avant l'appel du jury

- [ ] `docker compose -f docker-compose.prod.yml ps` : 7 services `Up (healthy)` (lancer 20 min avant, TEI déjà téléchargé)
- [ ] http://localhost:3000 et http://localhost:8000/docs ouverts
- [ ] 2 questions prêtes : une documentaire (« Comment est défini le panier moyen ? », Source Drawer) et une analytique (SQL + graphique)
- [ ] un terminal dans le venv : `pytest -q` (dernier résultat ici : 609 tests)
- [ ] GitHub ouvert sur la PR S7 avec les 6 jobs verts
- [ ] option K8s : `kubectl get pods,svc,ingress,hpa -n retailbi` prêt dans un 2e terminal
- [ ] quota LLM vérifié le matin (Groq) ; plan B : une question déjà en cache Redis répond en ~200 ms

### Déroulé de la démo (10 min)

1. (1 min) `docker compose ps` : 7 conteneurs healthy, `docker images` : API sous 350 Mo.
2. (3 min) question documentaire : flux SSE jeton par jeton, clic sur une citation : Source Drawer avec le chunk et son score.
3. (2 min) question analytique : SQL validé, tableau, graphique, télémétrie (TTFT, latence).
4. (1 min) bouton Stop pendant le streaming.
5. (1 min) `pytest -q` en direct.
6. (1 min) PR GitHub, CI verte (6 jobs).
7. (1 min) option K8s : `kubectl get pods,svc,ingress,hpa`, suppression d'un pod API sans coupure.

### Questions probables du jury (infra)

- **Pourquoi sortir les modèles dans TEI ?** Image API 284 Mo au lieu de ~1,5 Go, démarrage en secondes, l'API se réplique sans dupliquer 3 Go de modèles ; on dimensionne le calcul (TEI, éventuellement GPU) séparément du service web. Coût : un saut réseau de quelques millisecondes dans le cluster, mesuré dans `docs/latence_prod.md`.
- **Pourquoi Alpine pour l'API ?** Toutes nos dépendances existent en roues musllinux précompilées (aucun compilateur dans l'image). Risque connu de musl : roues manquantes ou plus lentes ; d'où l'image `full` en Debian slim comme repli.
- **Liveness ou readiness ?** Liveness = le processus répond (sinon redémarrage). Readiness = les dépendances sont prêtes (sinon retiré du Service, sans redémarrage). Mettre la base dans la liveness ferait redémarrer en boucle toutes les API quand PostgreSQL tombe.
- **Une panne de composant ?** Qdrant ou PostgreSQL en panne : `/ready` passe à 503, l'Ingress n'envoie plus de trafic au pod, `/health` montre lequel. Redis en panne : le cache est contourné, le chat répond sans cache. LLM en panne ou quota : paquet SSE `error` avec l'étape fautive, l'interface l'affiche. TEI en panne : la recherche échoue, la readiness le signale au prochain chargement.
- **Afflux de trafic ?** API sans état (hors mémoire des relances, gérée par l'affinité) : le HPA ajoute des pods sur le CPU. Limite honnête : un flux SSE attend surtout le LLM et consomme peu de CPU ; en production on mettrait à l'échelle sur le nombre de flux ouverts (métrique personnalisée, KEDA) et on surveillerait le quota du fournisseur LLM, qui est le vrai goulot.
- **Les relances avec plusieurs pods ?** La mémoire de conversation est dans le processus : l'Ingress hache l'en-tête `X-Session-Id` pour garder une conversation sur le même pod. Étape suivante : stocker les conversations dans Redis ou PostgreSQL pour rendre l'API totalement sans état.
- **10 millions de documents ?** Qdrant en cluster (shards répartis, réplicas), quantification scalaire ou binaire des vecteurs pour tenir en RAM, paramètres HNSW (`m`, `ef`) réglés sur le golden ; BM25 en mémoire ne tient plus : vecteurs creux dans Qdrant (bge-m3 sait produire des vecteurs sparse) ; ingestion par lots asynchrones ; TEI sur GPU.
- **Les secrets dans Kubernetes ?** Un Secret n'est qu'encodé en base64 : en production, chiffrement au repos d'etcd et Sealed Secrets ou External Secrets (coffre type Vault). Ici, le Secret est créé depuis `.env` et n'est jamais commité.
- **ingress-nginx ?** Le projet a été arrêté par Kubernetes en mars 2026 (plus de correctifs de sécurité). Nous l'utilisons parce que le gabarit du cours l'impose et qu'il marche en local ; en production on passerait à la Gateway API ou à un autre contrôleur (Traefik, contrôleur NGINX de F5), les annotations SSE ayant un équivalent.
- **Bases de données dans Kubernetes ?** Possible avec StatefulSet et volumes persistants (fait ici), mais en production on préfère une base managée ou un opérateur (CloudNativePG) pour les sauvegardes, la réplication et les mises à jour.

## 9. Dépannage

| Symptôme | Cause probable | Remède |
| --- | --- | --- |
| `embedder` reste `starting` longtemps | téléchargement des poids | `docker compose -f docker-compose.prod.yml logs -f embedder` ; attendre |
| `embedder` redémarre en boucle juste après « Warming up model » (`exited with code 137`) | préchauffage trop gros pour la limite de 4 Go (corrigé par `--max-batch-tokens 2048`) ou mémoire Docker insuffisante | vérifier que la branche est à jour ; sinon `docker info` (Total Memory) et augmenter la mémoire WSL 2, ou repli étape 5 |
| `backend` `unhealthy`, `/ready` dit `qdrant: erreur` | Qdrant pas prêt ou collection vide | `docker compose ... logs qdrant` ; collection : `python scripts\ingest.py` |
| `/ready` dit `postgres: erreur` | mot de passe lecture seule différent de la base | vérifier `POSTGRES_READONLY_PASSWORD` dans `.env` |
| UI : « Failed to fetch » | ouverte sur 127.0.0.1 au lieu de localhost | ouvrir http://localhost:3000 |
| `env_file ... required` refusé | Docker Compose trop ancien | mettre à jour Docker Desktop (Compose 2.24 ou plus) |
| K8s : pod `ErrImageNeverPull` ou `ImagePullBackOff` sur `retailbi-*` | cluster en mode kind, ou image non construite | Kubernetes en mode Kubeadm ; refaire l'étape 6.2. Avec kind : `kind load docker-image retailbi-backend:slim retailbi-frontend:k8s --name <cluster>` |
| K8s : `backend` `0/1` | données pas copiées | étape 6.4 |
| K8s : HPA `<unknown>/70%` | metrics-server pas prêt ou pas patché | refaire le patch de l'étape 6.1, attendre 1 min |
| K8s : http://retailbi.localhost ne répond pas | port 80 du PC déjà pris (IIS, autre serveur) | `kubectl get svc -n ingress-nginx` : EXTERNAL-IP doit être `localhost` ; libérer le port 80 |
| K8s : réponses par paquets | annotation SSE absente | `kubectl describe ingress retailbi -n retailbi` |

## 10. Ce qui a été vérifié ici, et ce qui ne l'a pas été

Vérifié dans le bac à sable (Linux, Docker 29) : construction des deux images (slim et frontend), tailles, UID 10001, imports de l'API sans torch, compose complet avec les 7 services `healthy` et un flux SSE de bout en bout (recherche hybride, reranking, puis appel LLM), système de fichiers en lecture seule, pré-vol CORS, ingestion via le client TEI, `seed_cluster.py` sur des conteneurs PostgreSQL et Qdrant de substitution, 25 manifestes valides (kubeconform strict), 609 tests, couverture 92 %, ruff, mypy, build du frontend.

**Pas vérifié ici** (réseau du bac à sable fermé à Hugging Face, ghcr.io partiel, registry.k8s.io et download.pytorch.org ; cluster local impossible) :

- les vrais conteneurs TEI ont été remplacés par un faux serveur aux mêmes routes : le démarrage de TEI avec bge-m3, sa consommation mémoire et la parité des scores sont à vérifier chez vous (étape 3) ;
- l'image `full` n'a pas été construite (download.pytorch.org bloqué) ;
- déploiement Kubernetes : fait depuis, le 28/12/2026, sur un cluster kind (ingress-nginx, metrics-server et HPA vérifiés ; blocage par les NetworkPolicy non testé) ;
- rien n'a été lancé sous Windows ni sur GitHub Actions (le 6e job de la CI est nouveau).
