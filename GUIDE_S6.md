# Guide séance 6 — Qualité, tests et CI/CD (pour Lamis)

Ce guide se suit dans l'ordre, dans **PowerShell**, depuis la **racine du dépôt** `retailbi-copilot`
(le dossier qui contient `app\`, `frontend\`, `tests\`). Chaque étape donne la commande et la sortie attendue.
Si une sortie est différente, copie-la telle quelle à Ranim (préfixe « Lamis : »), sans ton `.env`.

Durée estimée : 1 h 30 à 2 h, push et CI compris.

---

## Partie A — Le projet en 5 minutes (ce que tu n'as pas vu en S3 et S5)

### A.1 L'idée

RetailBI-Copilot : une category manager pose une question en français (« quelles couleurs se vendent le
plus ? »). Le copilote :

1. retrouve les définitions utiles (glossaire des KPI, dictionnaire de données, règles métier) par **RAG hybride** ;
2. demande au LLM (Groq) d'écrire une requête **SQL**, la **valide** (SELECT seul, liste blanche, LIMIT) et l'exécute
   en **lecture seule** sur PostgreSQL ;
3. répond **en streaming** (SSE) avec ses **preuves** : la requête, les lignes, les extraits cités [1], [2]...

Si la question est une définition (« c'est quoi le panier moyen ? »), le LLM répond `AUCUNE_REQUETE` et la
réponse vient seulement des documents.

### A.2 Le chemin d'une question

```
Navigateur (Next.js, frontend\)            hooks\useChatStream.ts
   │  POST /api/v1/chat/stream  {prompt, session_id, top_k}
   ▼
API FastAPI (app\main.py + app\routers\chat_v1.py)          ← S4 (toi) + S5 (Ranim)
   │  traduit les événements en paquets SSE : status / sources / token / done (+ sql, rows, error)
   ▼
CopilotService (app\services\text_to_sql.py)                ← S4
   ├─ 1. RAG : RAGEngine (app\services\rag_engine.py)       ← S3 (Ranim)
   │      dense Qdrant (bge-m3, Top-20) + BM25 (Top-20)
   │      → fusion RRF (k = 60) → reranker bge-reranker-base int8 (Top-5)
   │      → contexte = sections parentes dédoublonnées (corpus : 97 chunks « hybrid »)
   ├─ 2. LLM écrit le SQL → sql_guard.py le valide (1 correction permise)
   ├─ 3. ReaderExecutor : PostgreSQL, rôle retailbi_reader, lecture seule      ← S4 (base : Ranim)
   └─ 4. LLM rédige la réponse en streaming, en citant [n]
```

Base PostgreSQL : schéma `retail` en étoile (`fact_sales`, `dim_article`, `dim_customer`, `dim_date`,
`dim_channel`, `fact_stock` **synthétique**), échantillon 5 % des clients H&M. Qdrant ne stocke que le corpus texte.

### A.3 Ce que la S6 ajoute

La S6 ne change **aucune** fonctionnalité. Elle prouve que tout marche **sans** réseau, **sans** vrai LLM et
**sans** base, en moins de 3 secondes, et bloque automatiquement sur GitHub tout code non conforme.

| Fichier du paquet | Rôle |
|---|---|
| `pytest.ini` | `asyncio_mode = auto`, chemins `.` et `src` (remplace l'ancien) |
| `tests\conftest.py` | fixtures : `mock_qdrant_client`, `mock_embedder`, `mock_cross_encoder`, `mock_llm`, `mock_sql_executor`, `rag_engine`, `async_client` + **blocage du réseau** |
| `tests\test_rag_pipeline.py` | niveau 1 : DTO Pydantic (422, `top_k` 1 à 20), formule RRF, rerank, contexte, client LLM sur faux serveur |
| `tests\test_api_endpoints.py` | niveau 2 : flux SSE complet (status, sources, token, done), SQL, erreurs, 422, `/health`, 503 |
| `tests\test_hermeticity.py` | preuve : Internet bloqué, aucune clé LLM visible, modèles jamais chargés |
| `ruff.toml`, `mypy.ini` | règles Ruff (lint + format) et Mypy (plugin `pydantic.mypy`) |
| `requirements-ci.txt` | dépendances légères de la CI (pas de torch), outils épinglés |
| `.github\workflows\ci.yml` | CI : Ruff → Mypy → secrets → Pytest + couverture ≥ 80 %, et frontend |
| `scripts\check_repo.py` | aucun secret commité (règle -3 points) + données de test bien dans Git |
| `Dockerfile.backend`, `Dockerfile.frontend`, `.dockerignore`, `requirements-backend.txt` | préparés pour la S7 (pas encore construits) |
| `docs\RAPPORT_TESTS_S6.md` | rapport de tests à remplir avec tes vrais chiffres |

**Fichiers que la S6 ne touche pas** : `app\services\rag_engine.py`, `src\rag_core\`, `data\raw\corpus\`.
Ranim les améliore en parallèle sur sa branche ; Ruff les ignore temporairement (voir étape 4 et partie E).

---

## Partie B — Les étapes

### Étape 0 — Partir de `main` à jour, sur une nouvelle branche

```powershell
cd "CHEMIN\VERS\retailbi-copilot"
git status
git switch main
git pull
git switch -c feat/s6-qualite-ci
.\.venv\Scripts\Activate.ps1
python --version
```

Attendu : `git status` dit « nothing to commit, working tree clean » (sinon, demande à Ranim avant de continuer),
puis `Switched to a new branch 'feat/s6-qualite-ci'` et `Python 3.11.x`.

Vérifie que la S5 est bien sur `main` (sinon les tests SSE n'ont rien à tester) :

```powershell
Test-Path app\routers\chat_v1.py
Select-String -Path app\main.py -Pattern "chat_v1_router"
```

Attendu : `True`, puis une ligne contenant `app.include_router(chat_v1_router)`.

### Étape 1 — Dézipper le paquet

Place `seance6.zip` à la racine du dépôt, puis :

```powershell
Test-Path tests\conftest.py, pyproject.toml, .github\workflows\ci.yml
```

Note les trois `True`/`False`. Si `tests\conftest.py` ou `pyproject.toml` affiche `True`, envoie leur contenu à
Ranim avant de dézipper (le paquet remplace `conftest.py`, et un `[tool.ruff]` dans `pyproject.toml` serait ignoré).

```powershell
Expand-Archive -Path .\seance6.zip -DestinationPath . -Force
git status --short
```

Attendu (l'ordre peut varier) : `M pytest.ini` et des fichiers nouveaux `??` : `.dockerignore`, `.github/`,
`Dockerfile.backend`, `Dockerfile.frontend`, `GUIDE_S6.md`, `docs/RAPPORT_TESTS_S6.md`, `mypy.ini`,
`requirements-backend.txt`, `requirements-ci.txt`, `ruff.toml`, `scripts/check_repo.py`, `tests/conftest.py`,
`tests/test_api_endpoints.py`, `tests/test_hermeticity.py`, `tests/test_rag_pipeline.py`.

### Étape 2 — Installer les outils

```powershell
pip install -r requirements-ci.txt
ruff --version
mypy --version
```

Attendu : `ruff 0.17.7` et `mypy 2.5.0`. (Les versions sont épinglées : la CI utilise exactement les mêmes.)

### Étape 3 — Lancer la suite de tests

```powershell
pytest -v
```

Attendu : une ligne par test avec `PASSED`, et à la fin une ligne verte du type
`===== 210 passed in 1.9s =====`. Le nombre exact dépend du dépôt (ici, sur une copie reconstituée : environ
210 tests, dont 54 nouveaux de la S6). **Note le nombre et la durée** pour le rapport.

- La durée doit être **< 3 s**. Lance la commande **deux fois** : la première est plus lente (Python compile les
  fichiers). Ferme les applis lourdes si besoin.
- Si des tests de `test_chunking.py` ou `test_rag_engine.py` échouent : le corpus ou le golden ont changé.
  Envoie la sortie à Ranim (c'est sa partie), ne modifie pas ces tests toi-même.

### Étape 4 — Ruff (linter + formateur)

D'abord, Ruff reformate et corrige automatiquement :

```powershell
ruff format .
ruff check . --fix
```

Attendu : `NN files reformatted, MM files left unchanged` (une trentaine de fichiers reformatés est normal :
c'est la première fois), puis `All checks passed!` ou `Found X errors (X fixed, 0 remaining).`

Puis les deux commandes de l'audit :

```powershell
ruff check .
ruff format --check .
```

Attendu : `All checks passed!` puis `NN files already formatted`.

S'il reste des erreurs après `--fix`, envoie-les à Ranim. Ne lance **jamais** `--unsafe-fixes` sans demander.

Relance les tests (le formatage ne doit rien casser) :

```powershell
pytest -q
```

Attendu : même nombre de tests, tous `passed`.

### Étape 5 — Mypy (typage statique)

```powershell
mypy app
```

Attendu : `Success: no issues found in 13 source files` (le nombre de fichiers peut varier).

### Étape 6 — Couverture ≥ 80 %

```powershell
pytest -q --cov=app --cov-report=term-missing
```

Attendu : un tableau par fichier, puis une ligne `TOTAL ... 9x%`. Sur la copie reconstituée : **93 %**.
Note ton chiffre pour le rapport. La CI échoue si `TOTAL` passe sous 80 %.

### Étape 7 — Aucun secret, données de test dans Git

```powershell
git add -A
python scripts\check_repo.py
```

Attendu :

```
[OK] Aucun secret détecté dans NNN fichiers suivis par Git.
[OK] Les données de test (corpus, goldens) sont versionnées.
```

Si le script affiche une erreur :

- « fichier d'environnement suivi par Git » : `git rm --cached .env` puis vérifie que `.env` est dans `.gitignore`.
- « ressemble à un vrai secret » dans `.env.example` : remplace la valeur par `change-me`.
- « clé Groq probable » : **préviens Ranim tout de suite** (la clé est à régénérer sur console.groq.com, l'ancienne
  reste dans l'historique Git).
- « absents de Git » : ce sont nos propres fichiers texte (pas les CSV Kaggle), il faut les ajouter :
  `git add -f data/raw/corpus/glossaire_kpi.md` (et les autres listés). Les CSV restent hors Git.

Le script ne lit que les fichiers suivis par Git : ton `.env` local n'est jamais ouvert.

### Étape 8 — Répétition de la CI dans un environnement vide

La CI n'a ni torch, ni modèles, ni `.env`. On reproduit ça en local pour éviter les surprises :

```powershell
deactivate
py -3.11 -m venv .venv-ci
.\.venv-ci\Scripts\python -m pip install -q -r requirements-ci.txt
Rename-Item .env .env.bak; try { .\.venv-ci\Scripts\python -m pytest -q --cov=app --cov-fail-under=80 } finally { Rename-Item .env.bak .env }
Test-Path .env
.\.venv\Scripts\Activate.ps1
```

Attendu : `NNN passed`, `Required test coverage of 80% reached.`, puis `True` (ton `.env` est bien revenu :
le `try { } finally { }` le remet en place même si les tests échouent).

Ajoute `.venv-ci/` au `.gitignore` :

```powershell
Add-Content .gitignore "`n.venv-ci/"
```

Si l'erreur est `ModuleNotFoundError: No module named 'sentence_transformers'` (ou `torch`), envoie-la à Ranim :
`src\rag_core\embeddings.py` charge le modèle dès l'import, il faudra un petit correctif.

### Étape 9 — Commit, push, pull request

```powershell
git add -A
git status --short
git commit -m "S6 : tests async (mocks, SSE), Ruff, Mypy, CI GitHub Actions, Dockerfiles"
git push -u origin feat/s6-qualite-ci
```

Avant le commit, vérifie dans `git status --short` qu'il n'y a **ni** `.env`, **ni** `.venv-ci`, **ni** `.csv`.

Puis sur GitHub : bouton **Compare & pull request** → base `main` ← `feat/s6-qualite-ci` → **Create pull request**.
Ouvre l'onglet **Actions** : le workflow « CI - Qualité RetailBI-Copilot » tourne (3 à 5 minutes).

Attendu : 5 coches vertes : `1. Lint et format (Ruff)`, `2. Typage statique (Mypy)`, `3. Aucun secret commité`,
`4. Pytest async + couverture >= 80 %`, `5. Frontend (ESLint, TypeScript, build)`.
Si une étape est rouge : clique dessus, copie les 30 dernières lignes du journal et envoie-les à Ranim.

Quand tout est vert : **Merge pull request** (fusion dans `main`).

### Étape 10 — Badge et protection de `main`

Badge : ajoute en haut du `README.md` (remplace `PROPRIETAIRE` par le nom du compte GitHub du dépôt) :

```markdown
![CI](https://github.com/PROPRIETAIRE/retailbi-copilot/actions/workflows/ci.yml/badge.svg)

## Lancer les tests

    pip install -r requirements-ci.txt
    pytest -v                                    # < 3 s, aucun réseau, aucun vrai LLM
    pytest --cov=app --cov-report=term-missing   # couverture >= 80 %
    ruff check . ; ruff format --check . ; mypy app
```

Protection (« workflow sanctuarisé » demandé par le prof) — à faire par **Ranim** (propriétaire du dépôt) :
Settings → Branches → Add branch ruleset (ou « Add rule ») → branche `main` → cocher
« Require a pull request before merging » et « Require status checks to pass » → ajouter les 5 jobs ci-dessus.

### Étape 11 — Remplir le rapport

Ouvre `docs\RAPPORT_TESTS_S6.md` et remplace chaque « À MESURER » par tes chiffres (étapes 3, 5, 6 et le lien du
run vert). Commit + push sur une petite PR.

### Étape 12 (facultatif, S7) — Dockerfiles

Préparés mais **jamais construits** (pas de Docker disponible pour les tester). Essai si Docker Desktop tourne :

```powershell
docker build -f Dockerfile.frontend -t retailbi-frontend .
docker build -f Dockerfile.backend -t retailbi-backend .
```

Le backend télécharge torch CPU (plusieurs minutes). Les erreurs éventuelles seront traitées en S7.

---

## Partie C — Le flash-audit (5 minutes)

Prépare avant : terminal à la racine, `.venv` activé, onglet GitHub Actions ouvert sur la PR verte,
`tests\test_api_endpoints.py` ouvert à `test_chat_stream_protocol`.

| Minute | Ce que tu fais | Ce que tu dis |
|---|---|---|
| 1 | `pytest -v` | « N tests, tous verts : unitaires (DTO, RRF, rerank) et intégration (SSE, SQL, erreurs). » |
| 2 | montre la ligne `in X.XXs`, puis `pytest -v tests\test_hermeticity.py` | « Moins de 3 s. Aucun appel payant : conftest bloque le réseau et retire les clés, ce test le prouve. Qdrant, bge-m3, le reranker, le LLM et PostgreSQL sont des doublures (MagicMock, AsyncMock). » |
| 3 | `ruff check .` puis `ruff format --check .` puis `mypy app` ; montre `test_chat_stream_protocol` | « Zéro violation. Le test SSE ouvre le flux avec httpx.AsyncClient + ASGITransport, lit chaque ligne data:, décode le JSON et vérifie status → sources → token → done. » |
| 4 | onglet Actions : le run vert de la PR, les 5 jobs | « La CI tourne à chaque push et PR : lint → typage → secrets → tests avec couverture ≥ 80 %, et le build du frontend. main est protégée. » |
| 5 | questions | voir ci-dessous |

### Questions probables et réponses courtes

- **Pourquoi ne pas appeler le vrai LLM dans les tests ?** Coût et quotas (Groq nous a déjà bloqués en S3), lenteur,
  et surtout non-déterminisme : un test doit donner le même résultat à chaque fois.
- **Alors comment savez-vous que les réponses sont bonnes ?** Deux niveaux séparés. La CI vérifie la plomberie de
  façon déterministe (format SSE, citations, SQL validé). La qualité sémantique se mesure à part sur le **golden
  dataset** (15 questions, dont pièges et hors corpus) avec **Ragas** (Faithfulness, Answer Relevancy, Context
  Recall) et `eval_text2sql.py` : lancé à la main, pas à chaque commit, parce qu'il coûte et varie.
- **Détecter une hallucination en CI ?** Pas avec un vrai LLM. On teste ce qui l'empêche : prompt « uniquement les
  extraits », refus « Le corpus ne permet pas de conclure », SQL validé (lecture seule, liste blanche), citations
  reliées à un vrai chunk. Ragas Faithfulness mesure le reste sur le golden, hors CI.
- **AsyncMock ou MagicMock ?** `AsyncMock` pour ce qu'on attend avec `await` (la session SQL : `executor.run`),
  `MagicMock` pour le synchrone (Qdrant `search`, reranker `predict`). Le LLM est un faux générateur asynchrone
  (`ScriptedLLM`) car il doit **streamer** des morceaux.
- **Pourquoi ASGITransport ?** L'application FastAPI tourne en mémoire : pas de serveur, pas de port, pas de
  réseau, et le flux SSE est lu exactement comme le ferait le navigateur.
- **Le RAG est-il vraiment testé ?** Oui : la fixture `rag_engine` utilise le **vrai** `RAGEngine` (BM25, RRF,
  rerank, contexte) ; seules ses entrées/sorties externes sont simulées. Un test vérifie que le reranker remet en
  premier le bon chunk alors que Qdrant l'avait classé dernier.
- **80 % de couverture suffit ?** C'est un minimum, pas une preuve de qualité : on vise les chemins à risque
  (erreurs LLM, SQL refusé, base injoignable, 422, 503), pas seulement le cas heureux.
- **Pourquoi Ruff ?** Un seul outil (en Rust) remplace flake8, isort et black, en quelques millisecondes ; même
  version en local et en CI, donc même résultat.

---

## Partie D — Dépannage

| Symptôme | Cause probable | Solution |
|---|---|---|
| `ModuleNotFoundError: No module named 'app'` ou `'rag_core'` | lancé hors de la racine, ou ancien `pytest.ini` | `cd` à la racine ; vérifier que `pytest.ini` contient `pythonpath = . src` |
| `NetworkBlockedError: Connexion réseau interdite` | un test appelle un vrai service | c'est le garde-fou qui fonctionne : envoyer le nom du test à Ranim |
| `ruff : Le terme « ruff » n'est pas reconnu` | `.venv` pas activé | `.\.venv\Scripts\Activate.ps1` |
| `ruff format --check` échoue en CI mais pas en local | version différente | `pip install ruff==0.17.7` puis `ruff format .` |
| Suite > 3 s | premier lancement, antivirus, PC chargé | relancer ; `pytest -q --durations=5` montre les plus lents |
| CI : `FileNotFoundError ... data/raw/corpus` | corpus pas dans Git | étape 7 (`git add -f ...`) |
| CI job 5 rouge (`npm ci`) | `frontend\package-lock.json` absent de Git | `git add frontend/package-lock.json` |
| `Activate.ps1 cannot be loaded` | politique PowerShell | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |

---

## Partie E — Coordination avec la branche de Ranim (amélioration du RAG)

- La S6 ne modifie pas `rag_engine.py`, `src\rag_core\` ni le corpus. Ruff les ignore **temporairement**
  (`ruff.toml`, bloc `extend-exclude` marqué TEMPORAIRE) pour éviter des conflits de fusion.
- La S6 **reformate** les autres fichiers Python (étape 4). Si Ranim a aussi modifié par exemple
  `text_to_sql.py` ou `chat_v1.py` : sur sa branche, après avoir fusionné `main`, elle lance `ruff format .` ;
  les conflits restants se limitent à ses vraies modifications.
- Après la fusion de sa branche : retirer les 2 lignes TEMPORAIRE de `ruff.toml`, lancer `ruff format .`,
  `ruff check . --fix`, `mypy app`, `pytest -v`, puis commit.
- Si elle change le corpus (nombre de chunks, identifiants), les tests `test_chunking.py` / `test_rag_engine.py`
  et le golden sont à mettre à jour **sur sa branche**. Les tests S6 n'en dépendent pas (corpus simulé).
