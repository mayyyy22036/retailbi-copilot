# Séance 4 — Base PostgreSQL en étoile : pas-à-pas (Windows, PowerShell)

Faites les étapes **une par une** et collez la sortie de chaque commande dans le chat avant de passer à la suivante.
Toutes les commandes se lancent depuis le dossier du dépôt, avec le `.venv` activé.

## Ce qui est livré

| Fichier | Rôle |
| --- | --- |
| `sql/01_schema.sql` | Schéma `retail` : `dim_date`, `dim_channel`, `dim_article`, `dim_customer`, `fact_sales`, `fact_stock` |
| `sql/02_constraints.sql` | Clés primaires et étrangères, index, `ANALYZE` (posés après le chargement, plus rapide) |
| `scripts/load_star.py` | Refait toute la base en une commande (échantillon de clients, stock synthétique, rôle lecture seule) |
| `scripts/check_star.py` | Vérifie la base **avec le rôle en lecture seule** : comptes, pas de données personnelles, écriture refusée |
| `app/db/database.py` | Connexion SQLAlchemy 2.0 async + asyncpg (stack imposée), pour l'API de la S4 |
| `tests/test_load_star.py` | 20 tests hors ligne (aucune base, aucun LLM, < 1 s) |
| `requirements-s4-db.txt` | Dépendances |
| `env.example.ajout` | Variables à ajouter à `.env.example` et à votre `.env` |

## Choix à savoir expliquer au prof

- **Modèle en étoile** : une table de faits `fact_sales` (une ligne = un article vendu) entourée de dimensions. Le LLM
  écrit des jointures simples et toujours les mêmes, ce qui aide le Text-to-SQL.
- **Échantillon** : 5 % des clients par défaut (graine 42), mais **toute** la période 2018-2020 et **tous** leurs achats.
  On garde donc les tendances dans le temps et les paniers complets. Avec `--sample-pct 100` on charge tout (long).
- **Pas de données personnelles** : l'identifiant H&M est remplacé par un entier `customer_key` (la correspondance reste en
  mémoire et n'est jamais écrite), l'âge devient une tranche, le code postal, `FN` et `Active` ne sont pas chargés.
- **Rôle en lecture seule `retailbi_reader`** : ne voit que le schéma `retail`, transactions en lecture seule, délai max
  10 s. Même si le LLM écrit un `DELETE`, PostgreSQL le refuse. C'est la 2e barrière après la validation du SQL.
- **`fact_stock` synthétique** : H&M ne donne pas de stock. Photo hebdomadaire pour les 500 articles les plus vendus,
  graine fixe, `is_synthetic = true` imposé par une contrainte. Toujours le dire à l'oral.
- **Canaux** : `sales_channel_id` 1 et 2 ne sont pas documentés par H&M ; on ne les appelle donc pas « boutique » et
  « en ligne ».
- **Prix** : normalisés par H&M, ce sont des indices, pas des euros.

---

## Étape 0 — Branche Git (Lamis)

```powershell
cd "C:\Users\Mega Pc\Desktop\federateur bi data\retailbi-copilot"
git checkout -b feat/s4-sql-etoile
.\.venv\Scripts\Activate.ps1
```

## Étape 1 — Copier les fichiers

Dézippez `seance4_base.zip` **à la racine du dépôt** (les dossiers `sql/`, `scripts/`, `app/db/`, `tests/` se
fusionnent avec les vôtres). Puis :

```powershell
pip install -r requirements-s4-db.txt
python -m pytest tests/test_load_star.py -q
```

Attendu : `20 passed`.

## Étape 2 — Vérifier Postgres et le port

```powershell
docker compose ps
```

Attendu : `fashionbi_db` en `healthy` et `127.0.0.1:5433->5432`. Si vous voyez `0.0.0.0:5433`, ouvrez
`docker-compose.yml` et mettez pour le service postgres :

```yaml
    ports:
      - "127.0.0.1:${POSTGRES_PORT:-5432}:5432"
```

puis `docker compose up -d` et relancez `docker compose ps`.

## Étape 3 — Compléter le `.env`

Ouvrez `.env` (bloc-notes) et vérifiez qu'il contient **ces noms exacts** : `POSTGRES_USER`, `POSTGRES_PASSWORD`,
`POSTGRES_DB`, `POSTGRES_PORT=5433`. Ajoutez ensuite les lignes de `env.example.ajout` avec un vrai mot de passe pour
`POSTGRES_READONLY_PASSWORD` (inventez-le). Ajoutez aussi ces lignes à `.env.example` mais avec `change-me`.

Ne collez jamais le `.env` dans le chat. Vérifiez qu'il est ignoré par Git :

```powershell
git check-ignore .env
```

Attendu : `.env` s'affiche.

## Étape 4 — Essai rapide (2 millions de lignes lues seulement)

```powershell
python scripts/load_star.py --sample-pct 5 --max-rows 2000000
python scripts/check_star.py
```

Attendu : `RÉSULTAT : OK` à la fin du second script. Collez les deux sorties.

## Étape 5 — Chargement complet de l'échantillon

```powershell
python scripts/load_star.py --sample-pct 5
python scripts/check_star.py
```

Le script lit les 31,8 millions de lignes (quelques minutes) et en garde environ 5 %. Il affiche sa progression. Collez
les deux sorties : les nombres de lignes iront dans la fiche et les slides.

## Étape 6 — Regarder la base dans pgAdmin (facultatif)

Connexion : hôte `127.0.0.1`, port `5433`, base et utilisateur de votre `.env`. Le schéma s'appelle `retail`.
Connectez-vous aussi avec `retailbi_reader` et essayez un `DELETE` : il doit être refusé.

## Étape 7 — Commit (sans le `.env` ni les CSV)

```powershell
git status
git add sql scripts/load_star.py scripts/check_star.py app/db tests/test_load_star.py requirements-s4-db.txt .env.example docker-compose.yml
git commit -m "S4 : schéma en étoile, chargement des CSV, rôle en lecture seule"
git push -u origin feat/s4-sql-etoile
```

Avant le `git add`, vérifiez dans `git status` qu'aucun `.env` ni fichier `.csv` n'apparaît.

## Options utiles de `load_star.py`

| Option | Effet |
| --- | --- |
| `--sample-pct 5` | pourcentage de clients gardés (défaut 5) |
| `--since 2019-09-23` | ne garder que la dernière année |
| `--seed 42` | graine de l'échantillon et du stock |
| `--stock-top-n 500` | nombre d'articles avec un stock synthétique |
| `--max-rows 2000000` | essai rapide |
| `--raw-dir data/raw` | dossier des CSV |
| `--skip-role` | ne pas créer le rôle en lecture seule |

Le script est **rejouable** : il supprime et recrée le schéma `retail` à chaque lancement (le reste de la base, par
exemple l'historique de conversation de l'API, n'est pas touché).

## Ce qui n'a pas été vérifié

Testé ici sur PostgreSQL 16 avec de faux CSV au format H&M (600 000 transactions) : chargement, contrôles et refus
d'écriture OK. **Pas testé sur les vrais fichiers ni sous Windows** : la durée réelle et les volumes viendront de votre
étape 5.
