# Séance 4 — API FastAPI, SSE et Text-to-SQL

## Fichiers

| Fichier | Rôle |
| --- | --- |
| `app/main.py` | API FastAPI async : `/health`, `/schema`, `/sql`, `/chat/stream` (SSE) |
| `app/schemas.py` | DTO Pydantic v2 (requête, réponses, événements SSE) |
| `app/services/schema_catalog.py` | Tables et colonnes du schéma `retail` : prompt du LLM + liste blanche |
| `app/services/sql_guard.py` | Validation du SQL avant exécution (SELECT seul, liste blanche, LIMIT, fonctions interdites) |
| `app/services/text_to_sql.py` | Pipeline : RAG -> SQL -> validation -> exécution `retailbi_reader` -> réponse en streaming |
| `scripts/ask_api.py` | Pose une question à l'API et affiche les événements |
| `scripts/eval_text2sql.py` | Exactitude d'exécution sur `data/text2sql_golden.json` (22 questions) |
| `tests/test_sql_guard.py`, `tests/test_text_to_sql.py`, `tests/test_api.py`, `tests/fakes_s4.py` | 57 tests hors ligne, sans vrai LLM, < 1 s |

## Commandes (racine du dépôt, `.venv` activé)

```powershell
pip install -r requirements-s4-api.txt
python -m pytest tests/test_sql_guard.py tests/test_text_to_sql.py tests/test_api.py -q    # attendu : 57 passed
uvicorn app.main:app --host 127.0.0.1 --port 8000                                          # fenêtre 1, la laisser ouverte
```

Dans une **deuxième** fenêtre PowerShell (`.venv` activé) :

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
python scripts/ask_api.py "Quelles sont les 5 couleurs (colour_group_name) les plus vendues en unités sur toute la période ?"
python scripts/ask_api.py "Comment définit-on le panier moyen dans ce projet ?"
python scripts/ask_api.py "Quelle est la marge brute par couleur ?"
python scripts/eval_text2sql.py --pause 5
```

## Contrat SSE de `POST /chat/stream`

Corps : `{"question": "...", "mode": "auto" | "sql" | "doc"}` (question de 3 à 500 caractères).

| Événement | Contenu | Quand |
| --- | --- | --- |
| `retrieval` | chunks (id, section, scores), contextes, latences | toujours en premier |
| `sql_rejected` | essai, SQL, raison | SQL refusé par la validation ou par PostgreSQL (une correction autorisée) |
| `sql` | requête validée, tables, LIMIT | question chiffrée |
| `rows` | colonnes, lignes (200 max), `synthetic` | après exécution ; `synthetic` = utilise le stock synthétique |
| `token` | morceau de texte | réponse en streaming |
| `done` | réponse complète, `kind` (`sql` ou `doc`), latences (`ttft_ms`, `total_ms`...) | fin normale |
| `error` | étape (`retrieval`, `llm`, `sql`, `database`), message | fin en erreur |

## Sécurité (deux barrières)

1. `sql_guard.py` refuse tout ce qui n'est pas un SELECT sur les tables `retail` autorisées, et force un LIMIT.
2. L'exécution passe par le rôle `retailbi_reader` (lecture seule, schéma `retail` seulement, 10 s maximum).

## Limites connues

- Testé avec un faux LLM et un faux RAG, sur PostgreSQL 16 avec des données factices : les chiffres réels
  (exactitude, TTFT, P95) viennent uniquement de `eval_text2sql.py` lancé sur votre machine.
- Le golden Text-to-SQL a été rédigé par Claude : le relire avant de présenter le score.
- Écrit sans les templates de la séance 4 du prof : comparer avec son `main.py`, `schemas.py`, `models.py`.
