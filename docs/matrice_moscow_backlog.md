# Backlog Technique MoSCoW — Projet Fédérateur AI-BD_BI
## FashionBI-Copilot — User Stories & Critères d'Acceptation

> Les IDs US-01 à US-14 **reprennent ceux du gabarit du prof**. Les IDs **US-15 et suivants** sont spécifiques à notre sujet. Valeurs entre `[crochets]` à valider.

---

## 1. MUST HAVE (Indispensables pour la Livraison Finale S7)

| ID | User Story Technique | Critères d'Acceptation (DoD) | Séance Cible |
| :-: | :--- | :--- | :-: |
| **US-01** | **Ingestion & Chunking Structuré**<br>En tant que Data Engineer, je veux charger les données et découper le corpus documentaire (dictionnaire, glossaire KPI, descriptions d'articles) avec métadonnées. | - Script Python asynchrone avec gestion des erreurs.<br>- Chargement des CSV H&M (31,8 M transactions) dans PostgreSQL par lots (`COPY`).<br>- Payload des chunks (imposé en S2) : `doc_id`, `source`, `page`, `category`, `content`, plus `chunk_id`, `type_objet`, `table`.<br>- Aucune perte d'information sur les définitions et les formules.<br>- Modèle décisionnel **en étoile** (`fact_sales`, `dim_article`, `dim_customer`, `dim_date`, `dim_channel`) avec index et partitionnement mensuel. | **S2** |
| **US-02** | **Indexation Vectorielle HNSW**<br>En tant que système RAG, je veux insérer les vecteurs denses dans Qdrant pour accélérer la recherche sémantique. | - Qdrant et PostgreSQL démarrés via Docker Compose.<br>- Index HNSW, distance Cosine.<br>- Temps d'insertion $< 50$ ms par batch de 64 chunks. | **S2** |
| **US-03** | **Retrieval Hybride & Reranking**<br>En tant que moteur de recherche, je veux fusionner dense + BM25 puis reranker pour retrouver les bonnes tables et les bonnes définitions de KPI. | - Top-20 initial en recherche hybride (RRF).<br>- Cross-Encoder `bge-reranker-base` réduisant au Top-5.<br>- Recall@5 mesuré $\ge 80\%$ sur le Golden Dataset. | **S3** |
| **US-04** | **API REST FastAPI & Schémas Pydantic v2**<br>En tant qu'application cliente, je veux interroger l'API via des endpoints typés et validés. | - Schémas `QueryRequest` et `QueryResponse` Pydantic v2 stricts.<br>- HTTP 422 si chaîne vide ou hors limites.<br>- Swagger / OpenAPI généré. | **S4** |
| **US-05** | **Génération de Réponse en Streaming SSE**<br>En tant qu'utilisateur, je veux recevoir la réponse mot par mot avec ses sources. | - Endpoint `/api/v1/chat/stream` émettant des Server-Sent Events.<br>- Payload SSE : chunks sources, scores de similarité, **requête SQL et lignes retournées**.<br>- TTFT $< 800$ ms. | **S4 / S5** |
| **US-06** | **Interface Web Réactive (React / Angular)**<br>En tant qu'utilisateur final, je veux saisir ma question, voir la réponse en streaming et inspecter ses sources. | - Composant chat avec états (idle, loading, error).<br>- Source Drawer affichant le texte exact des chunks cités **et la requête SQL exécutée**.<br>- Zéro rechargement de page. | **S5** |
| **US-07** | **Assurance Qualité & CI/CD Automatisée**<br>En tant que Lead Developer, je veux que chaque commit déclenche tests et linter. | - 4 tests Pytest obligatoires, avec mocks du LLM et de la base vectorielle.<br>- Workflow GitHub Actions vert (Ruff + Mypy + Pytest), couverture $\ge 80\%$. | **S6** |
| **US-08** | **Conteneurisation de Production Multi-Stage**<br>En tant qu'ingénieur DevOps, je veux déployer le système via Docker Compose de production. | - Dockerfile multi-stage, utilisateur non-root.<br>- Secrets injectés uniquement par variables d'environnement. | **S7** |
| **US-15** | **Text-to-SQL Sécurisé sur PostgreSQL** *(spécifique)*<br>En tant que décisionnaire, je veux poser une question analytique en langage naturel et obtenir un résultat fiable. | - Le schéma et les définitions de KPI sont fournis au LLM par le retrieval (US-03).<br>- Validation : SELECT uniquement, liste blanche de tables, `LIMIT`, `statement_timeout`.<br>- Exécution avec un rôle **lecture seule** et une liste blanche de colonnes (aucune donnée personnelle exposée).<br>- **Execution accuracy $\ge 80\%$** sur un Golden Dataset de ~50 questions-SQL.<br>- Routage simple question documentaire / question analytique. | **S3 / S4** |

---

## 2. SHOULD HAVE (Forte Valeur Ajoutée Industrielle)

| ID | User Story Technique | Critères d'Acceptation | Séance Cible |
| :-: | :--- | :--- | :-: |
| **US-09** | **Tracing MLOps (Langfuse / OpenTelemetry)**<br>En tant que responsable IA, je veux tracer chaque étape de la chaîne. | - Latence par étape (embedding, retrieval, rerank, génération SQL, exécution SQL, synthèse).<br>- Tokens consommés et coût estimé. | **S3 / S4** |
| **US-10** | **Cache Sémantique Redis**<br>En tant qu'architecte, je veux cacher les requêtes similaires. | - Seuil cosinus $> 0.95$, réponse en $< 50$ ms.<br>- Invalidation configurable. | **S4** |
| **US-11** | **Évaluation Continue Ragas**<br>En tant que Data Scientist, je veux évaluer automatiquement sur un benchmark. | - Pipeline périodique : Faithfulness, Answer Relevance, execution accuracy. | **S3** |
| **US-16** | **Alertes de Rupture Proche** *(spécifique)*<br>En tant que merchandiser, je veux être alerté quand la couverture de stock d'un article devient critique. | - Table `fact_stock` **générée par un script reproductible** (`generate_stock.py`, graine fixée), colonne `is_synthetic`, déclarée synthétique.<br>- Règle : couverture prévue = stock ÷ ventes prévues par jour (US-21), seuil `[X jours]` configurable.<br>- Requête planifiée, alertes visibles dans l'interface. | **S5 / S6** |
| **US-17** | **Détection de Produits et Couleurs en Hausse** *(spécifique)*<br>En tant que category manager, je veux voir ce qui progresse. | - Taux de croissance des ventes par période (fenêtres SQL), par article, catégorie et couleur.<br>- Résultats vérifiables par requête de référence. | **S4 / S5** |
| **US-19** | **KPI Automatisés & Dashboard** *(spécifique)*<br>En tant que décisionnaire, je veux un tableau de bord de KPI prédéfinis. | - 4 à 6 KPI (CA, volume, rotation, panier moyen…) sur vues matérialisées.<br>- Définitions de chaque KPI identiques à celles du glossaire. | **S5** |
| **US-21** | **Prévision Simple des Ventes** *(spécifique)*<br>En tant que category manager, je veux une prévision des ventes par article ou catégorie. | - Modèle statistique léger `[méthode à choisir]`.<br>- Backtest sur les dernières semaines réelles masquées.<br>- **MAE inférieure à celle d'une base naïve** (par exemple répéter la semaine précédente). | **S4 / S5** |
| **US-22** | **Explication des Alertes par le Copilot** *(spécifique)*<br>En tant que décisionnaire, je veux comprendre pourquoi un article est en alerte. | - Réponse en streaming citant la requête SQL, les chiffres et la prévision utilisée.<br>- Sources visibles dans le Source Drawer. | **S5 / S6** |

---

## 3. COULD HAVE (Différenciateurs M2 Optionnels)

| ID | User Story Technique | Critères d'Acceptation |
| :-: | :--- | :--- |
| **US-12** | **Manifestes Kubernetes de Déploiement** | Deployments, Services, ConfigMaps, Ingress et HPA. |
| **US-13** | **Routage Agentique Multi-Outils** | Dispatch automatique entre retrieval documentaire, requête SQL et calculatrice (au-delà du routage simple de US-15). |
| **US-14** | **Support Multimodal (Image + Tableau)** | Ingestion de tableaux complexes ou d'images produit via un modèle de vision. |
| **US-18** | **Veille de Tendances sur Documents** *(spécifique)* | Corpus de documents de tendances en source libre `[à identifier]`, indexé dans Qdrant et croisé avec les ventes. |
| **US-20** | **Rejeu de Flux (Ingestion Incrémentale)** *(spécifique)* | Rejeu des transactions par date, vectorisation et mise à jour incrémentale. |

---

## 4. WON'T HAVE (Exclus du Périmètre Projet)

- Décision automatique de commande ou de production : le système prévient, l'humain décide.
- Entraînement *from scratch* ou fine-tuning de modèles de fondation.
- Facturation SaaS (Stripe, abonnements).
- Interface mobile native iOS / Android.
