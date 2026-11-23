# Fiche de Cadrage d'Ingénierie — Projet Fédérateur AI-BD_BI
## FashionBI-Copilot : assistant décisionnel Text-to-SQL + RAG hybride pour la mode retail

> Statut : **version de travail S1** — les valeurs entre `[crochets]` sont à compléter ou à valider avec l'enseignant.

---

### 1. Fiche d'Identité du Projet

- **Nom du Projet :** `FashionBI-Copilot`
- **Membres de l'Équipe :**
  1. *[Nom Prénom — Rôle : Lead Data / Retrieval]*
  2. *[Nom Prénom — Rôle : Lead Backend / MLOps / Frontend]*
- **Lien du Dépôt GitHub :** `[https://github.com/organisation/fashionbi-copilot]` (dépôt **privé**, voir §6)
- **Branche de travail principale :** `main` (protégée)

---

### 2. Cadrage du Problème Métier ("Problem-First")

#### 2.1 Persona Cible & Contexte Opérationnel

- **Utilisateur visé :** *Category manager / merchandiser d'une enseigne de mode omnicanale (magasins + e-commerce).*
- **Point de douleur majeur (*pain point*) :** pour répondre à une question de pilotage (« quelles couleurs progressent depuis 8 semaines dans la catégorie Ladieswear ? », « quels articles ont une rotation qui s'effondre ? »), elle dépend d'un analyste BI qui écrit du SQL sur des **dizaines de millions de lignes de transactions**. Le délai se compte en jours, et les définitions de KPI (rotation, taux de rupture, marge) varient d'un tableau de bord à l'autre.
- **Limite des approches classiques (Pourquoi l'IA générative ?) :**
  - Les tableaux de bord figés ne répondent pas aux questions ad hoc.
  - Une recherche par mots-clés ou Elasticsearch ne sait pas interroger des **données chiffrées**.
  - Un LLM seul invente du SQL et des chiffres : il faut lui fournir le schéma et les définitions métier par RAG, et **prouver** chaque résultat en montrant la requête exécutée.

#### 2.2 Proposition de Valeur

Une interface de chat en streaming où la décisionnaire pose sa question en langage naturel. Le système retrouve les bonnes tables et les bonnes définitions de KPI (RAG hybride + reranking), génère une requête SQL **validée et en lecture seule**, l'exécute, et répond en citant la requête, les lignes et la définition du KPI utilisée. Objectif mesuré : **execution accuracy ≥ 80 %** sur un Golden Dataset de questions-SQL.

Le système ne fait pas que répondre : il **prévient**. Une couche proactive (Should Have) prévoit les ventes, signale les ruptures prévues et les produits ou couleurs en hausse, et le copilot explique chaque alerte avec ses preuves. La décision d'agir reste humaine.

---

### 3. Données & Volumétrie

- **Format des données sources :**
  `[ ] PDF multi-colonnes` `[x] JSON/CSV` `[x] Tables relationnelles SQL` `[x] Markdown` `[ ] Images/Scans`
- **Source principale (données réelles) :** jeu *H&M Personalized Fashion Recommendations* (Kaggle) :
  - `transactions_train` : ≈ **31,8 M de transactions** (sept. 2018 → sept. 2020) ;
  - `articles` : ≈ **105 500 articles** (type de produit, couleur, groupe, etc.) ;
  - `customers` : ≈ **1,37 M de clients**.
  - **Licence :** usage non commercial / académique ; téléchargement via un compte Kaggle avec acceptation des règles. *[À relire avant tout dépôt dans `data/raw/`.]*
- **Corpus documentaire (côté RAG) :** dictionnaire de données, glossaire des KPI (définitions, formules, exemples SQL) rédigés par l'équipe, et descriptions d'articles *[présence d'une colonne de description à confirmer à l'inspection du fichier]*.
- **Base décisionnelle à construire (modèle en étoile) :** le jeu brut ne contient que 3 tables (transactions, articles, clients), ce qui est trop simple pour un « BI Copilot sur base décisionnelle complexe ». Nous le modélisons en étoile : `fact_sales`, `fact_stock` (synthétique), `dim_article` (hiérarchie produit → groupe → couleur), `dim_customer`, `dim_date` (semaine, mois, saison), `dim_channel`. Cette complexité est ce qui rend le Text-to-SQL difficile et mesurable.
- **Donnée simulée (déclarée) :** le jeu ne fournit pas de niveaux de stock. La table `fact_stock` est **générée par un script reproductible** (`generate_stock.py`, graine fixée) à partir des ventes réelles : stock initial proportionnel aux ventes moyennes, réapprovisionnement périodique, bruit aléatoire. Chaque ligne porte `is_synthetic = true`. Le cœur des ventes reste réel, et la partie synthétique est annoncée dans le README, l'interface et la soutenance.
- **Volumétrie initiale (PoC S1–S3) :** échantillon de `[1 à 3 M]` transactions, `[10 000 à 20 000]` articles, corpus documentaire de `[2 000 à 5 000]` chunks *(estimations)*.
- **Volumétrie cible en production :** les **31,8 M** de transactions complètes dans PostgreSQL ; `[≈ 100 000+]` chunks côté Qdrant si toutes les descriptions d'articles sont indexées.
- **Fréquence de mise à jour des données :** `[x] Statique` (historique) · `[ ] Batch quotidien` · `[ ] Temps réel` — *un rejeu de flux simulé est prévu en Could Have.*

---

### 4. Architecture Technique & Composants RAG

- **Stratégie de Chunking :** `[ ] Recursive Character` `[ ] Semantic Chunking` `[x] Parent-Document / Hierarchical`
  - Une entrée de glossaire ou de dictionnaire = un chunk, rattaché à sa section parente. Une description d'article = un chunk.
  - *Taille de chunk visée :* `256–512 tokens` | *Overlap :* `64 tokens`
  - *Payload imposé par la S2 :* `doc_id`, `source`, `page`, `category`, `content`, complétés par `chunk_id`, `type_objet`, `table`. Pour le glossaire, `page` contient la section.
- **Modèle d'Embeddings :** `BAAI/bge-m3` (Dimension : `1024`) — *[à confirmer après test en S2]*
- **Base Vectorielle retenue :** `[x] Qdrant` `[ ] Milvus` `[ ] pgvector`
  - *Justification :* filtrage par métadonnées (type d'objet, table, domaine métier), index HNSW, support de la recherche dense + sparse, et image Docker officielle simple à orchestrer.
- **Base relationnelle :** PostgreSQL 16 pour les 31,8 M de transactions et l'historique conversationnel. Index, **partitionnement par mois** et **vues matérialisées** pour les agrégats fréquents.
- **Reranker (Cross-Encoder) :** `BAAI/bge-reranker-base` (Top-20 → Top-5)
- **LLM de Génération :** `[LLM via API — modèle à confirmer]`
- **Prévision (Should Have) :** modèle statistique léger `[méthode à choisir en S3-S4, par exemple moyenne mobile saisonnière ou lissage exponentiel]`, évalué par backtest sur les dernières semaines réelles. Une bibliothèque légère s'ajoute à la stack sans rien remplacer (à annoncer à l'enseignant).
- **Chaîne de traitement :**
  1. Question en langage naturel.
  2. Routage simple : question documentaire (définition d'un KPI), analytique (SQL) ou de prévision / alerte (outil de prévision).
  3. Retrieval hybride dense + BM25, fusion RRF, reranking (schéma + glossaire).
  4. Génération du SQL.
  5. **Validation** (SELECT uniquement, liste blanche de tables, `LIMIT`, `statement_timeout`) puis exécution avec un rôle PostgreSQL **lecture seule**.
  6. Synthèse en streaming SSE, avec sources : chunks cités, requête SQL et lignes retournées.

---

### 5. Métriques Quantitatives & SLAs

*Cibles proposées, à valider avec l'enseignant.*

| Métrique | Définition / Outil | Objectif Cible (KPI) |
| :--- | :--- | :---: |
| **Execution Accuracy (Text-to-SQL)** | Résultat de la requête générée = résultat de la requête de référence, sur un Golden Dataset de ~50 questions | $\ge 80\%$ |
| **Recall@10 (Retrieval schéma / glossaire)** | Présence de l'élément de vérité (table, définition) dans le top-10 | $\ge 85\%$ |
| **Context Recall (Ragas)** | Le contexte récupéré contient l'information nécessaire à la réponse de référence | $\ge 0.80$ / 1.00 |
| **Faithfulness (Ragas)** | Absence d'affirmation non sourcée dans la réponse | $\ge 0.85$ / 1.00 |
| **Answer Relevance (Ragas)** | Adéquation de la réponse à la question | $\ge 0.80$ / 1.00 |
| **Latence First-Token (TTFT)** | Temps d'affichage du premier token en streaming | $< 800$ ms |
| **MAE de prévision (backtest)** | Erreur absolue moyenne des ventes hebdomadaires prévues sur les dernières semaines masquées, face à une base naïve | $<$ MAE de la base naïve |
| **Latence E2E P95** | Temps total, sur les requêtes pré-agrégées | $< 3.5$ s |
| **Latence SQL P95** | Exécution seule, avec index et vues matérialisées | $< 1$ s |

*Note : sur 31,8 M de lignes, certaines requêtes non agrégées dépasseront ces seuils. Elles sont traitées par vues matérialisées, ou signalées à l'utilisateur pendant le streaming.*

---

### 6. Gestion des Risques & Garde-fous

- **Prévention des Hallucinations :** injection systématique de la directive : *« Si l'information n'est pas présente dans les extraits ci-dessus, répondez explicitement que le corpus ne permet pas de conclure. »* Chaque chiffre de la réponse renvoie à la requête exécutée.
- **SQL dangereux ou erroné :** validation syntaxique (SELECT uniquement), liste blanche de tables, rôle PostgreSQL en lecture seule, `LIMIT` et `statement_timeout`, journalisation de chaque requête. Les erreurs de jointure sont mesurées par l'execution accuracy.
- **Filtrage PII et accès aux données sensibles :** la table clients contient des colonnes potentiellement personnelles (identifiant client, âge, code postal) *[à confirmer à l'inspection du fichier]*. Le LLM n'a accès qu'à une **liste blanche de colonnes** ; les identifiants sont pseudonymisés ; les requêtes ne peuvent pas renvoyer de ligne individuelle de client (agrégats uniquement, seuil minimal de regroupement).
- **Protection des Secrets :** variables d'environnement via `.env` (jamais commité). `.gitignore` étanche (pénalité de 3 points en cas d'oubli).
- **Isolation Réseau :** Qdrant et PostgreSQL confinés dans un réseau Docker interne privé.
- **Licence des données :** dépôt GitHub **privé** ; seul un **petit échantillon** dans `data/raw/` ; le jeu complet est téléchargé localement depuis Kaggle et n'est jamais commité.
- **Donnée simulée :** la table de stock est synthétique ; elle est déclarée comme telle partout (README, interface, soutenance).

---

### 7. Points à Valider avec l'Enseignant

1. **Source Drawer pour une réponse SQL :** la « source » affichée est la requête exécutée, les lignes retournées et les chunks de glossaire. Est-ce acceptable au regard du standard n°3 ?
2. **Stock synthétique :** nous l'annonçons comme tel (Should Have, script reproductible). Une confirmation de principe suffit.
3. **Stack :** une bibliothèque de prévision légère s'ajoute à la pile imposée sans rien remplacer. Est-ce acceptable ?
4. **Licence H&M / Kaggle :** confirmer qu'un échantillon dans un dépôt privé est conforme à l'exigence « données réelles dans `data/raw/` ».
