# FashionBI-Copilot

Assistant décisionnel pour la mode retail : on pose une question en français, le système trouve les bonnes données, écrit une requête SQL validée, l'exécute et répond en streaming en montrant ses preuves. Il prévient aussi, avec une prévision des ventes et des alertes.

Projet fédérateur M2 AI-BD_BI, thème **BI Copilot** (Text-to-SQL assisté par RAG hybride).

> Statut : **Séance 7 — livraison.** Pile complète conteneurisée (`docker-compose.prod.yml`) et manifestes Kubernetes (`k8s/`). Guide : [GUIDE_S7.md](GUIDE_S7.md).

## Le problème

Une category manager d'une enseigne de mode veut savoir quelles couleurs montent ou quels articles vont manquer. Aujourd'hui elle dépend d'un analyste qui écrit du SQL sur des dizaines de millions de lignes : des jours d'attente, et des définitions de KPI qui varient d'un tableau de bord à l'autre. Les dashboards figés ne répondent pas aux questions ad hoc, et un LLM seul invente des chiffres.

## Ce que fait le copilot

| Type de question | Exemple | Ce qui se passe |
| --- | --- | --- |
| Analytique | « Quelles couleurs progressent depuis 8 semaines ? » | Retrieval des tables et définitions, SQL généré et validé, exécution, réponse avec requête et lignes |
| Documentaire | « Comment calcule-t-on la rotation de stock ? » | Retrieval hybride dans le glossaire, réponse avec passage cité |
| Prévision / alerte *(Should Have)* | « Quels articles risquent la rupture ? » | Prévision des ventes, jours de couverture, alerte expliquée |

Le système prévient, l'humain décide : aucune commande n'est passée automatiquement.

## Architecture

```mermaid
flowchart LR
    U["Interface web<br/>Next.js"] -- "SSE" --> API["API FastAPI<br/>async + Pydantic v2"]
    API --> R{"Routeur"}
    R -- "définition KPI<br/>ou choix des tables" --> RET["Retrieval hybride<br/>dense + BM25 + RRF"]
    RET --> Q[("Qdrant<br/>HNSW")]
    RET --> RR["Reranker<br/>bge-reranker-base"]
    RR --> GEN["Génération SQL<br/>LLM via API"]
    R -- "question analytique" --> RET
    GEN --> VAL["Validation SQL<br/>SELECT seul, liste blanche"]
    VAL --> PG[("PostgreSQL 16<br/>modèle en étoile")]
    R -- "prévision / alerte" --> FC["Outil de prévision"]
    FC --> PG
    API --> HIST[("PostgreSQL<br/>historique")]
```

Chaque réponse renvoie ses sources : chunks cités, requête SQL exécutée et lignes retournées, affichés dans un tiroir latéral (*Source Drawer*).

## Stack technique

| Couche | Technologie |
| --- | --- |
| Backend | Python 3.11+, FastAPI async, Pydantic v2, SQLAlchemy 2.0 async + asyncpg |
| Retrieval | Qdrant (HNSW), BM25, fusion RRF, `BAAI/bge-m3`, reranker `BAAI/bge-reranker-base` |
| Streaming | Server-Sent Events (`sse-starlette`) |
| Frontend | Next.js 14, React 18, TailwindCSS |
| Qualité | Pytest + pytest-asyncio, Ruff, Mypy, Ragas |
| DevOps | Docker, Docker Compose, GitHub Actions, Kubernetes (Could Have) |

## Données

- **Source :** jeu *H&M Personalized Fashion Recommendations* (Kaggle) : environ 31,8 M de transactions (2018-2020), 105 000 articles, 1,37 M de clients.
- **Licence :** usage non commercial et académique. Le dépôt est **privé** et ne contient qu'un petit échantillon (`data/raw/sample/`).
- **Donnée synthétique :** le jeu n'a pas de niveaux de stock. La table `fact_stock` est générée par un script reproductible et marquée `is_synthetic = true`. Les ventes, elles, sont réelles.
- Détails et marche à suivre : [`data/raw/README.md`](data/raw/README.md).

## Démarrage rapide

```bash
git clone <url-du-depot> && cd fashionbi-copilot
cp .env.example .env            # puis remplacer chaque CHANGE_ME
docker compose up -d
docker compose ps               # qdrant et db doivent être "healthy"
```

- Dashboard Qdrant : http://localhost:6333/dashboard
- PostgreSQL : `localhost:5432` (identifiants dans ton `.env`)

Les ports ne sont publiés que sur `127.0.0.1`.

### Production locale conteneurisée (séance 7)

```bash
docker compose -f docker-compose.prod.yml up --build -d
docker compose -f docker-compose.prod.yml ps   # 7 services "Up (healthy)"
```

- Interface : http://localhost:3000 · Swagger : http://localhost:8000/docs · disponibilité : http://localhost:8000/ready
- 7 services : `qdrant`, `db`, `redis`, `embedder` (bge-m3) et `reranker` (bge-reranker-base) servis par
  Text Embeddings Inference, `backend` (image < 350 Mo, UID 10001, système de fichiers en lecture seule), `frontend`.
- Kubernetes (option d'excellence) : `kubectl apply -k k8s/` (StatefulSets PostgreSQL et Qdrant, Deployments,
  Services, Ingress SSE, HPA, PDB, NetworkPolicy). Pas à pas complet dans [GUIDE_S7.md](GUIDE_S7.md).

### Ingestion du corpus (séance 2)

```bash
pip install -r requirements-ingest.txt
python scripts/ingest.py --dry-run      # statistiques de chunking, sans Qdrant
python scripts/ingest.py --recreate     # indexe 100 % du corpus (bge-m3 + Qdrant)
python scripts/search_test.py -q "Comment calcule-t-on le panier moyen ?"
python scripts/search_test.py -q "colonne des couleurs" --category dictionnaire
python scripts/benchmark_chunking.py --embedder BAAI/bge-m3 --out docs/benchmark_chunking.md
python scripts/check_dictionary.py --raw-dir data/raw   # dictionnaire vs vrais CSV
pytest                                   # tests hors ligne (Qdrant en mémoire)
```

Le script de démo (4 min) est dans `docs/demo_s2.md`.

## Structure du dépôt

```
fashionbi-copilot/
├── README.md
├── docker-compose.yml       # développement : Qdrant + PostgreSQL
├── docker-compose.prod.yml  # production locale : 7 services (S7)
├── Dockerfile.backend       # API, multi-stage, < 350 Mo, UID 10001 (S7)
├── Dockerfile.frontend      # Next.js standalone, UID 10001 (S7)
├── k8s/                     # manifestes Kubernetes + scripts (Secret, copie des données, charge)
├── .env.example            # modèle de variables (jamais de vrai secret)
├── .gitignore              # étanche : .env, données, caches
├── data/raw/               # README + échantillon (CSV complets locaux) + corpus/ (3 documents RAG)
├── data/eval/              # 10 questions de référence du benchmark
├── src/rag_core/           # chunking, embeddings, accès Qdrant
├── docs/                   # fiche de cadrage, backlog MoSCoW, choix de la base vectorielle, pitch
├── scripts/                # make_sample.py (S1) ; ingest.py, search_test.py, benchmark_chunking.py, check_dictionary.py (S2)
├── app/                    # API FastAPI (S4-S7)
├── frontend/               # Next.js (S5)
├── tests/                  # Pytest (chunking, pipeline d'indexation)
└── .github/workflows/      # CI (S6)
```

## Équipe et responsabilités

| Membre | Rôle principal | Responsabilités |
| --- | --- | --- |
| `[Nom Prénom]` | Lead Data / Retrieval | Ingestion, Qdrant, retrieval hybride, évaluation Ragas, prévision |
| `[Nom Prénom]` | Lead Backend / Frontend / MLOps | API, Text-to-SQL sécurisé, interface, CI/CD, conteneurs |

Les deux membres relisent mutuellement chaque *pull request*.

## Feuille de route

| Séance | Contenu | Livrable |
| --- | --- | --- |
| S1 | Cadrage, backlog, dépôt | Fiche de cadrage, backlog MoSCoW, ce dépôt |
| S2 | Ingestion et base vectorielle | `scripts/ingest.py`, collection Qdrant |
| S3 | Retrieval hybride et évaluation | Hybride + reranker, benchmark Ragas |
| S4 | Backend | API FastAPI, streaming SSE, Text-to-SQL |
| S5 | Frontend | Chat en streaming, Source Drawer |
| S6 | Qualité | Tests, CI verte, couverture ≥ 80 % |
| S7 | Livraison | Images multi-stage, Docker Compose de production, manifestes Kubernetes, soutenance |

## Conventions Git

- `main` est protégée : on travaille sur des branches `feat/…`, `fix/…`, `docs/…` puis *pull request*.
- Messages en [Conventional Commits](https://www.conventionalcommits.org/) : `feat: …`, `fix: …`, `docs: …`, `chore: …`.
- **Aucun secret dans Git** : seul `.env.example` est commité, avec des valeurs `CHANGE_ME`.

## Documentation

- [Fiche de cadrage](docs/fiche_cadrage_projet.md)
- [Backlog MoSCoW](docs/matrice_moscow_backlog.md)
- [Choix de la base vectorielle](docs/choix_base_vectorielle.md)
- [Pitch du flash-audit](docs/pitch_flash_audit.md)






