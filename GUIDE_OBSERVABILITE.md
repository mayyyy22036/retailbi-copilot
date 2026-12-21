# Tracing, cache sémantique et KPI : US-09, US-10, US-19

Ce paquet couvre trois SHOULD HAVE du backlog. Il ne touche ni au frontend, ni à `text_to_sql.py`, ni à `rag_engine.py`. Tous les tests sont hors ligne : pas de vrai LLM, pas de vrai Redis, pas de PostgreSQL.

| US | Critère du backlog | Ce qui est livré |
| --- | --- | --- |
| **US-09** Tracing | Latence par étape (embedding, retrieval, rerank, génération SQL, exécution SQL, synthèse), jetons, coût estimé | Une trace par question. Elle va dans `logs/traces.jsonl`, sur `GET /api/v1/metrics` et, en option, dans **Langfuse v4** (OpenTelemetry). `scripts/latency_report.py` calcule les p50 et p95 |
| **US-10** Cache Redis | Cosinus > 0,95, réponse en < 50 ms, invalidation configurable | Recherche exacte (sans embedding) puis sémantique (bge-m3, seuil 0,95). Un **garde-fou BI** empêche de confondre « septembre » et « août ». Invalidation par TTL, par `CACHE_VERSION`, par `POST /api/v1/cache/invalidate`, et automatique au rafraîchissement des KPI |
| **US-19** KPI | 4 à 6 KPI sur vues matérialisées, définitions identiques au glossaire | 6 KPI dans la vue `retail.mv_kpi` (jour, semaine, mois, année, par canal). Les définitions viennent du glossaire lui-même. `GET /api/v1/kpi`, `/kpi/summary` et `/kpi/definitions` |

## Fichiers du zip

| Fichier | Rôle |
| --- | --- |
| `app/services/semantic_cache.py` | Cache (exact + sémantique), signature BI, stockage Redis ou mémoire, disjoncteur |
| `app/services/observability.py` | Traces, compteur de jetons, p50/p95, export Langfuse (OTLP) |
| `app/services/pipeline.py` | Entoure le flux du chat : cache, puis chaîne complète chronométrée, puis mise en cache |
| `app/services/kpi.py`, `app/routers/insights.py` | KPI et routes `/api/v1/kpi`, `/metrics`, `/cache` |
| `sql/03_kpi_views.sql`, `scripts/kpi_views.py` | Vue matérialisée : `--create`, `--refresh`, `--check` (comparaison avec des requêtes de référence) |
| `scripts/patch_observabilite.py` | Branche le tout (1 expression dans `chat_v1.py`, 4 lignes dans `main.py`, `.gitignore`) |
| `scripts/bench_cache.py`, `data/cache_pairs.json` | Calibrage du seuil avec le vrai bge-m3 : 15 paraphrases et 15 pièges |
| `scripts/latency_report.py` | Tableau p50/p95 par étape à partir des traces |
| `docker-compose.redis.yml` | Redis du cache (port 6380, healthcheck) |
| `docker-compose.langfuse.yml`, `scripts/gen_langfuse_env.py` | Langfuse v4 auto-hébergé (port 3001), secrets générés |
| `tests/test_semantic_cache.py`, `test_observability.py`, `test_kpi.py`, `test_chat_observe.py` | 70 tests, environ 0,5 s |
| `env.observabilite.ajout`, `requirements-observabilite.txt` | Lignes à ajouter au `.env`, paquet `redis` |

---

## Étapes (PowerShell, à la racine du dépôt, `.venv` activé)

### 1. Installer

Arrête uvicorn (Ctrl+C), puis :

```powershell
Expand-Archive -Path "$HOME\Downloads\observabilite_kpi.zip" -DestinationPath "$env:TEMP\obs" -Force
Copy-Item "$env:TEMP\obs\*" . -Recurse -Force
pip install -r requirements-observabilite.txt
python scripts/patch_observabilite.py
```

Attendu : trois lignes `[OK]` (ou `[déjà fait]`). Si tu vois `[ÉCHEC]`, rien n'a été modifié : envoie-moi la ligne.

Ouvre ensuite `env.observabilite.ajout`, copie son contenu **à la fin de ton `.env`**, puis lance :

```powershell
python -m pytest -q
```

Attendu : **aucun `failed`**, en moins de 3 s. Le nombre de tests dépend de ce que tu as déjà installé ; ce paquet en ajoute 70.

### 2. Lancer Redis (cache)

```powershell
docker compose -f docker-compose.redis.yml up -d
docker compose -f docker-compose.redis.yml ps
```

Attendu : `retailbi_redis ... (healthy)  127.0.0.1:6380->6379/tcp`. Redis tourne seul, à côté de ton `docker-compose.yml`, et redémarre avec Docker Desktop.

### 3. Créer la vue des KPI

```powershell
python scripts/kpi_views.py --create
python scripts/kpi_views.py --check
```

Attendu : `[OK] retail.mv_kpi créée : ... lignes en ... s` (environ 2 600 lignes : 742 jours, 106 semaines, 25 mois, 3 années, chaque fois pour 3 canaux), puis un tableau où chaque ligne finit par `OK`, et enfin `toutes les valeurs de la vue = requêtes de référence`. **Copie-moi cette sortie** : c'est la preuve chiffrée de US-19.

> Quand les données changent, relance `python scripts/kpi_views.py --refresh`, par exemple après `load_star.py` ou `generate_stock.py` (le stock du fil « prévision et alertes »). Le cache est vidé en même temps.

### 4. Relancer l'API et vérifier les routes

Fenêtre 1 : `uvicorn app.main:app --host 127.0.0.1 --port 8000`. Fenêtre 2 :

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/kpi/summary?grain=mois" | ConvertTo-Json -Depth 5
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/kpi?grain=semaine&start=2020-08-01&end=2020-09-22" | ConvertTo-Json -Depth 4
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/cache/stats"
```

Attendu : le résumé compare **août 2020 à juillet 2020**. Septembre 2020 est incomplet (22 jours sur 30), donc la règle du glossaire l'exclut. La série par semaine signale la dernière semaine avec `complete = False`. Côté cache, tu dois voir `reachable : True`.

### 5. Essayer le cache dans l'interface

Pose **deux fois** la même question, par exemple `Quelles couleurs se vendent le plus en 2020 ?`. Pose-la ensuite reformulée (`Quelles sont les couleurs les plus vendues en 2020 ?`), puis avec un autre mois ou une autre année.

- La 2ᵉ fois : réponse quasi immédiate. Le paquet `done` contient `cache.hit = true` et `kind = "exact"`.
- Reformulée : `kind = "semantic"` si le cosinus est ≥ 0,95.
- Autre année : jamais servie par le cache (garde-fou BI).

Les questions de suivi (« analyse ces résultats », « et le mois dernier ? ») ne passent **jamais** par le cache, car elles dépendent de la conversation. Quand une réponse vient du cache, la mémoire de conversation est remise à jour, donc « et par mois ? » marche ensuite normalement.

### 6. Calibrer le seuil (preuve chiffrée pour l'audit)

```powershell
python scripts/bench_cache.py --markdown docs/bench_cache.md
```

Le script charge bge-m3 (comme l'API) et affiche, pour les seuils de 0,85 à 0,97 :

- combien de paraphrases sont servies par le cache ;
- combien de pièges seraient servis **à tort**, sans puis avec le garde-fou ;
- le temps d'encodage d'une question.

**Copie-moi le tableau.** Il dira si 0,95 est le bon seuil. Je n'ai pas pu le lancer ici (pas de bge-m3) : aucun chiffre n'existe encore.

### 7. Mesurer la latence (US-09)

Après une dizaine de questions dans l'interface :

```powershell
python scripts/latency_report.py --markdown docs/latence.md
```

Le tableau donne le TTFT et la durée totale (p50/p95), séparés entre réponses calculées et réponses du cache, puis chaque étape. **Copie-le-moi.**

### 8. Langfuse (facultatif, environ 3 à 4 Go de mémoire)

Les traces existent déjà sans Langfuse (étape 7). Langfuse ajoute l'interface web de la trace, étape par étape.

```powershell
python scripts/gen_langfuse_env.py
docker compose -f docker-compose.langfuse.yml --env-file .env.langfuse up -d
docker compose -f docker-compose.langfuse.yml --env-file .env.langfuse ps
```

1. Le premier démarrage télécharge environ 2 Go et prend 2 à 3 minutes. Attends que `langfuse-web` soit `healthy`.
2. Copie dans ton `.env` les 4 lignes `LANGFUSE_...` affichées par le script, puis relance uvicorn.
3. Ouvre http://localhost:3001. L'e-mail est `admin@retailbi.local` et le mot de passe est `LANGFUSE_INIT_USER_PASSWORD` dans `.env.langfuse`.
4. Pose une question : la trace `copilot-chat` apparaît dans *Tracing*, avec ses étapes, ses jetons et son coût.

`.env.langfuse` contient des secrets : il est déjà dans `.gitignore`, ne le commite pas (−3 points).

---

## Ce qu'il faut savoir (et dire à l'audit)

- **Jetons estimés.** Le client LLM de la S3 ne récupère pas le champ `usage` du fournisseur, donc les jetons sont estimés à « caractères / 4 ». Toutes les traces le signalent (`estimated: true`). Le coût vaut 0 tant que `LLM_PRICE_*` est à 0 (plan gratuit). Pour un coût réaliste, recopie les prix de la page de ton fournisseur.
- **< 50 ms.** Une question **identique** (après normalisation de la casse, des accents et de la ponctuation) est servie sans embedding. Ici, avec un vrai Redis et un faux copilote, la recherche a pris environ 0,3 ms et le premier mot est arrivé en 2 ms. Une question **reformulée** coûte un encodage bge-m3 en plus : 358 à 1 172 ms dans tes mesures du 16/12. C'est bien moins que 2,5 à 9 s, mais au-dessus de 50 ms. `bench_cache.py` mesure ce temps sur ton PC.
- **Pas de surcoût quand le cache ne répond pas.** Le vecteur calculé pour le cache est réutilisé par la recherche dense (pas de second encodage).
- **Redis arrêté** : le cache se coupe 30 s, et le copilote répond normalement.
- **Langfuse** : depuis le 16/11/2026, Langfuse n'accepte plus les traces par l'ancienne API `/api/public/ingestion`. L'export passe donc par OpenTelemetry (`/api/public/otel/v1/traces`). Il a été vérifié ici sur un vrai Langfuse 4.101 : 6 observations par question, types `generation` pour les appels LLM, jetons et modèle bien lus.
- **Questions de prévision et d'alerte** : si le paquet du fil « prévision et alertes » est installé, ces questions passent par son propre circuit, sans cache ni trace.
- **Rotation du stock** : stock **synthétique**, valeur de démonstration, tous canaux seulement (le stock n'est pas ventilé par canal).
- **Clients actifs** : non additif. Le total d'une plage de plusieurs mois vaut donc `null`, car additionner les mois compterait plusieurs fois le même client.

## Dépannage

| Symptôme | Cause et solution |
| --- | --- |
| `KPI indisponibles : vue retail.mv_kpi absente` | Lance `python scripts/kpi_views.py --create` |
| `permission denied for materialized view mv_kpi` | Relance `--create` : il redonne le droit de lecture à `retailbi_reader` |
| `cache/stats` : `reachable : False` | Redis arrêté : `docker compose -f docker-compose.redis.yml up -d` |
| Réponse du cache périmée | `Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/cache/invalidate` (ajoute `-Headers @{"X-Admin-Token"="..."}` si `CACHE_ADMIN_TOKEN` est défini) |
| Le prompt ou le modèle LLM a changé | Passe `CACHE_VERSION=v2` dans le `.env`, puis relance uvicorn |
| `metrics` : `langfuse.last_error` contient `401` | Clés `LANGFUSE_*` du `.env` différentes de celles de `.env.langfuse` |
| Port 3001 déjà pris | Change `LANGFUSE_WEB_PORT` dans `.env.langfuse` et `LANGFUSE_HOST` dans `.env` |
