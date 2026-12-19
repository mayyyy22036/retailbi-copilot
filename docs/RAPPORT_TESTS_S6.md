# Rapport de tests et qualité — séance 6 (RetailBI-Copilot)

> Remplir les cases « À MESURER » avec les sorties réelles (PowerShell en local, onglet Actions sur GitHub).
> Ne rien recopier d'un autre groupe ni d'une estimation : le prof demande des chiffres prouvés.

## 1. Commandes

```powershell
pytest -v                                   # suite complète (doit durer moins de 3 s)
pytest --cov=app --cov-report=term-missing  # couverture du backend (seuil CI : 80 %)
ruff check .                                # linter (0 violation)
ruff format --check .                       # formatage
mypy app                                    # typage statique (plugin pydantic.mypy)
python scripts/check_repo.py                # aucun secret commité + données de test versionnées
```

## 2. Résultats

| Mesure | Valeur | Source |
|---|---|---|
| Nombre de tests | À MESURER | `pytest -v` (ligne finale « N passed ») |
| Durée de la suite | À MESURER (cible < 3 s) | `pytest -v` (« in X.XXs ») |
| Couverture `app/` | À MESURER (seuil 80 %) | ligne TOTAL de `pytest --cov=app` |
| Ruff | À MESURER | `ruff check .` -> « All checks passed! » |
| Mypy | À MESURER | `mypy app` -> « Success: no issues found » |
| CI GitHub Actions | À MESURER (lien du run vert) | onglet Actions, dernière PR |

## 3. Stratégie de test (pyramide)

| Niveau | Fichiers | Ce qui est vérifié | Doublures |
|---|---|---|---|
| 1. Unitaire (< 5 ms) | `tests/test_rag_pipeline.py`, `test_sql_guard.py`, `test_chunking.py`, `test_confidence.py` | DTO Pydantic v2 (prompt vide, `top_k` hors [1, 20], champ inconnu), formule RRF k = 60, rerank, contexte parent, garde SQL lecture seule | Qdrant, bge-m3, bge-reranker-base, LLM (`MagicMock`, `AsyncMock`, `httpx.MockTransport`) |
| 2. Intégration (< 200 ms) | `tests/test_api_endpoints.py`, `test_api.py`, `test_chat_v1.py`, `test_text_to_sql.py` | Route SSE `/api/v1/chat/stream` (paquets status, sources, token, done, ordre), HTTP 422, `/health`, 503, chemin SQL complet | `httpx.AsyncClient` + `ASGITransport`, session PostgreSQL `AsyncMock` |
| 3. Sémantique (hors CI) | `scripts/evaluate_ragas.py`, `scripts/eval_text2sql.py`, `scripts/calibrate_confidence.py` | Faithfulness, Answer Relevancy, Context Recall sur le golden ; exactitude SQL | vrai LLM (payant, non déterministe) : lancé à la main, jamais dans la CI |

Garde-fou : `tests/conftest.py` bloque toute connexion réseau hors de la machine locale et retire les clés
LLM de l'environnement ; `tests/test_hermeticity.py` le prouve.

## 4. Limites connues

- `mypy --strict` signale encore des `dict` sans paramètres de type (surtout dans `rag_engine.py`) : la CI
  utilise une configuration stricte sans `--strict` complet (voir `mypy.ini`).
- `app/services/rag_engine.py` et `src/rag_core/` sont temporairement exclus de Ruff (modifiés en parallèle
  sur une autre branche) : à réintégrer après la fusion (voir `ruff.toml`).
- Dockerfiles préparés pour la séance 7, pas encore construits.
