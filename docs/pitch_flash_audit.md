# Pitch du Flash-Audit S1 — FashionBI-Copilot

**Format imposé :** 4 minutes chrono par groupe (3 min de pitch + 1 min de questions), noté sur 20.

| Minute | Contenu | Points de la grille |
| :-: | --- | --- |
| 1 | Persona et point de douleur | Pertinence du problème (/5) |
| 2 | Architecture et choix techniques | Conception de l'architecture (/5) |
| 3 | Métriques et backlog Must Have | Métriques (/4) et backlog (/4) |
| 4 | Questions de l'enseignant | Clarté du pitch et dépôt Git (/2) |

Le texte ci-dessous fait environ 140 mots par minute, soit le rythme d'une minute chacune. Dites-le avec vos mots : le plus important est de tenir le temps.

---

## Minute 1 — Le problème *(Personne A)*

« Bonjour. Notre utilisatrice est une category manager d'une enseigne de mode. Pour savoir quelles couleurs montent ou quels articles vont manquer, elle dépend d'un analyste qui écrit du SQL sur des dizaines de millions de lignes. Résultat : des jours d'attente, et des définitions de KPI qui changent d'un tableau de bord à l'autre.

Les dashboards figés ne répondent pas aux questions ad hoc, et un LLM seul invente des chiffres.

Notre solution, FashionBI-Copilot, lui permet de poser sa question en français. Le système trouve les bonnes tables et les bonnes définitions, écrit une requête SQL validée en lecture seule, l'exécute et répond en streaming, en montrant la requête et les lignes utilisées. Il prévient aussi : prévision des ventes et alertes de rupture prévue.

Nos données sont réelles : environ 31,8 millions de transactions H&M entre 2018 et 2020, et 105 000 articles. »

## Minute 2 — L'architecture *(Personne B)*

« Une interface Next.js reçoit la réponse en SSE depuis une API FastAPI asynchrone avec Pydantic v2. Un routeur distingue trois types de questions.

Pour retrouver une définition de KPI ou les bonnes tables, nous faisons un retrieval hybride dans Qdrant : dense avec BGE-M3 plus BM25, fusion RRF, puis reranking par bge-reranker-base.

Pour une question analytique, le LLM génère le SQL. Nous le validons : SELECT uniquement, liste blanche de tables, limite de lignes, timeout. Puis il s'exécute sur PostgreSQL 16 avec un rôle en lecture seule. Les ventes sont modélisées en étoile, avec index, partitionnement mensuel et vues matérialisées.

Nous avons choisi Qdrant pour le filtrage sur métadonnées, l'hybride dense et sparse, et parce que c'est un seul conteneur à lancer. Tout démarre avec Docker Compose. »

## Minute 3 — Métriques et backlog *(Personne A)*

« Nous mesurons tout, sans jugement au feeling. Pour le Text-to-SQL : execution accuracy d'au moins 80 % sur un Golden Dataset d'une cinquantaine de questions. Pour le retrieval et la génération : Recall@10 d'au moins 85 %, Faithfulness 0,85, Answer Relevance 0,80, Context Recall 0,80, et premier token sous 800 millisecondes. La prévision est jugée par sa MAE face à une méthode naïve.

Backlog Must Have : ingestion et indexation en S2, retrieval hybride avec reranker en S3, API et streaming en S4, interface avec tiroir de sources en S5, CI en S6, conteneurs en S7, et le Text-to-SQL sécurisé. En Should : la prévision et les alertes.

Une précision honnête : le jeu n'a pas de niveaux de stock. Le stock est donc synthétique et annoncé comme tel. Les ventes, elles, sont réelles. »

## Minute 4 — Questions *(les deux)*

Voir la préparation ci-dessous.

---

## Questions probables et réponses

**Pourquoi du RAG si on fait du Text-to-SQL ?**
Sans contexte, le LLM invente des colonnes et ne connaît pas nos définitions de KPI. Le RAG lui fournit les bonnes tables et la bonne définition, et nous le mesurons avec le Recall@10.

**Comment évitez-vous un SQL dangereux ?**
Validation SELECT uniquement, liste blanche de tables et de colonnes, `LIMIT`, `statement_timeout`, et un rôle PostgreSQL en lecture seule. Chaque requête est journalisée.

**Le stock synthétique n'est-il pas de la triche ?**
Non, parce qu'il est déclaré. Un script reproductible le génère à partir des ventes réelles, chaque ligne porte `is_synthetic = true`, et nous le disons dans le README, l'interface et l'oral. Les alertes de rupture sont un démonstrateur, pas un constat sur une vraie enseigne.

**Comment savez-vous que votre prévision est bonne ?**
Backtest : on masque les dernières semaines réelles, on prédit, et on compare la MAE à celle d'une méthode naïve. Si on ne la bat pas, nous le disons.

**Pourquoi Qdrant plutôt que pgvector ?**
Séparer la recherche vectorielle de l'entrepôt de 31,8 M de lignes, pour éviter qu'ils se concurrencent. pgvector reste notre plan B, puisque PostgreSQL est déjà dans la stack.

**Quelle latence sur 31,8 M de lignes ?**
C'est un risque que nous traitons : index, partitionnement mensuel, vues matérialisées, objectif de 1 seconde au P95 sur le SQL. Nous ne l'avons pas encore mesuré, ce sera fait en S2-S4. Une requête lourde est signalée à l'utilisateur pendant le streaming.

**Que montre le Source Drawer pour une réponse SQL ?**
La requête exécutée, les lignes retournées et les chunks de glossaire utilisés. Nous voulons confirmer avec vous que c'est acceptable pour le standard d'explicabilité.

**Qu'en est-il des données personnelles ?**
La table clients contient des colonnes potentiellement personnelles. Le LLM n'accède qu'à une liste blanche de colonnes, les identifiants sont pseudonymisés et les requêtes ne renvoient que des agrégats.

**Et la licence des données ?**
Le jeu est publié pour un usage non commercial et académique. Notre dépôt est privé, avec un petit échantillon seulement.

**Quelle mémoire pour les vecteurs ?**
Un vecteur de 1 024 dimensions en float32 pèse 4 Ko. Les 105 542 articles feraient environ 0,43 Go avant l'index HNSW. Le glossaire est négligeable.

---

## À poser à l'enseignant

1. Le Source Drawer peut-il afficher une requête SQL et ses lignes comme « source » ?
2. Une bibliothèque de prévision légère peut-elle s'ajouter à la stack imposée ?
3. Le stock synthétique, annoncé comme tel, est-il acceptable ?
4. Un échantillon dans un dépôt privé suffit-il pour l'exigence « données réelles » ?

## Checklist avant de passer

- [ ] Dépôt GitHub créé, privé, `main` protégée, prof et binôme invités
- [ ] README avec schéma d'architecture lisible sur GitHub
- [ ] `.gitignore` poussé et `git status` ne montre aucun `.env`
- [ ] Fiche de cadrage et backlog dans `docs/`
- [ ] Pitch répété avec un chronomètre : 3 minutes, pas plus
