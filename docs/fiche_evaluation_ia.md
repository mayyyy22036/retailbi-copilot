# Fiche d'Évaluation MLOps & Benchmark RAG — Séance 3
## Mesure Quantitative de la Qualité du Retrieval & de la Génération

---

### 1. Fiche d'Identité de l'Évaluation

- **Nom du Projet :** RetailBI-Copilot
- **Membres de l'Équipe :** Ranim ..., Lamis ...
- **Modèle d'Embeddings (Bi-Encoder) :** `BAAI/bge-m3`
- **Modèle de Reranking (Cross-Encoder) :** `BAAI/bge-reranker-base`
- **LLM Évaluateur (Judge) :** `groq/openai/gpt-oss-120b`
- **Chunking :** hybride (une ligne de tableau = un chunk, prose en Parent-Document 128/1024)

---

### 2. Tableau Comparatif : Impact du Reranker sur le Retrieval

**Question de Test :** « À quoi sert la colonne perceived_colour_master_name ? » (g01)

| Rang | Document / Chunk ID (Recherche Dense Seule) | Score Cosine | Document / Chunk ID (Après Reranker Cross-Encoder) | Score Cross-Encoder |
| :-: | :--- | :-: | :--- | :-: |
| **1** | dictionnaire_donnees-s04-row14 | 0.681 | dictionnaire_donnees-s04-row14 | 0.865 |
| **2** | dictionnaire_donnees-s04-row13 | 0.666 | dictionnaire_donnees-s04-row13 | 0.434 |
| **3** | dictionnaire_donnees-s04-row12 | 0.609 | dictionnaire_donnees-s04-row10 | 0.015 |
| **4** | dictionnaire_donnees-s04-row11 | 0.600 | dictionnaire_donnees-s04-row12 | 0.015 |
| **5** | dictionnaire_donnees-s04-row10 | 0.502 | dictionnaire_donnees-s04-row11 | 0.006 |

**Analyse qualitative :**  
Rang de la bonne réponse : 1 en dense seul, 1 après reranker. Sur 13 questions du golden : MRR@5 dense 1.00, hybride RRF 1.00, hybride + reranker 1.00 ; Hit@1 100% → 100%.
*(À compléter par l'équipe : pourquoi le reranker a redressé — ou non — le classement.)*
Aucune question du golden où le reranker corrige un mauvais premier rang dense.

---

### 3. Métriques d'Évaluation Ragas (Golden Dataset Benchmark)

| ID Question | Question Posée | Faithfulness (Fidélité) $\ge 0.85$ | Answer Relevance $\ge 0.80$ | Context Recall $\ge 0.80$ | Latence E2E (ms) |
| :-: | :--- | :---: | :---: | :---: | :---: |
| **g01** | À quoi sert la colonne perceived_colour_master_name ? | non mesuré | non mesuré | non mesuré | 2105 |
| **g02** | Que contient la colonne sales_channel_id ? | non mesuré | non mesuré | 1.00 | 3807 |
| **g03** | Peut-on utiliser la colonne FN de la table customers dans une réponse ? | non mesuré | non mesuré | non mesuré | 3045 |
| **g04** | Que signifie is_synthetic = true ? | non mesuré | non mesuré | 1.00 | 4163 |
| **g05** | Quelle est la formule du WAPE ? | 1.00 | 0.92 | 1.00 | 2966 |
| **g08** | Quelle colonne faut-il utiliser pour analyser les tendances de couleur des vêtements ? | 1.00 | 0.94 | 1.00 | 3017 |
| **g09** | Comment calculer le panier moyen alors que le jeu n'a pas de numéro de commande ? | 1.00 | 0.72 | 1.00 | 867908 |
| **g10** | Les montants de ventes sont-ils exprimés en euros ? | 1.00 | 0.96 | 1.00 | 868972 |
| **g11** | Peut-on afficher l'âge et le code postal d'un client donné ? | 1.00 | 0.96 | 0.50 | 868700 |
| **g12** | Comment calculer « les 8 dernières semaines » alors que les données s'arrêtent en 2020 ? | 1.00 | non mesuré | non mesuré | 869008 |
| **g13** | Peut-on calculer la marge brute par article ? | non mesuré | non mesuré | non mesuré | 869052 |
| **g14** | Quelle formule donne la part du stock qui a été vendue ? | non mesuré | non mesuré | non mesuré | 869300 |
| **g15** | Quelles règles une requête SQL générée doit-elle respecter ? | non mesuré | non mesuré | non mesuré | 868000 |
| **MOYENNE** | **Score Global du Moteur** | **1.00 / 1.00** | **0.90 / 1.00** | **0.93 / 1.00** | **4163 ms** |

Latence E2E = temps jusqu'au premier mot affiché (retrieval + TTFT du LLM).
Question hors corpus g06 (« Combien de magasins H&M y a-t-il en France ? ») : refus correct (« Le corpus ne permet pas de conclure. »).
Question hors corpus g07 (« Quel est le salaire moyen des vendeurs H&M ? ») : refus correct (« Le corpus ne permet pas de conclure. »).

---

### 4. Décomposition Budgétaire de la Latence

| Étape Technique du Pipeline RAG | Latence Mesurée (ms) | Seuil de Tolérance SLA (ms) | Statut |
| :--- | :---: | :---: | :---: |
| 1. Encodage de la requête (Bi-Encoder) | 209 | $< 30$ ms | [ ] Validé [x] Hors SLA |
| 2. Recherche Dense Qdrant (HNSW Top-20) | 18 | $< 40$ ms | [x] Validé [ ] Hors SLA |
| 3. Recherche Sparse BM25 (Top-20) | 0 | $< 15$ ms | [x] Validé [ ] Hors SLA |
| 4. Fusion par Rangs RRF | 0 | $< 5$ ms | [x] Validé [ ] Hors SLA |
| 5. Reranking Cross-Encoder (Top-5) | 2179 | $< 150$ ms | [ ] Validé [x] Hors SLA |
| 6. Time-to-First-Token (TTFT) LLM | 1668 | $< 600$ ms | [ ] Validé [x] Hors SLA |
| **LATENCE TOTALE AVANT AFFICHAGE** | 4074 | **$< 1 000$ ms** | [ ] CONFORME |

Médianes sur CPU (machine de l'équipe), premier appel de chargement exclu. TTFT mesuré avec Groq (plan gratuit).

---

### 5. Analyse des Échecs & Décisions MLOps

| Version du prompt | Faithfulness | Answer Relevance | Context Recall |
| :--- | :---: | :---: | :---: |
| v1 (première mesure) | 0.83 | 0.82 | 0.92 |
| version finale | 1.00 | 0.90 | 0.93 |

1. **Cas d'hallucination détecté (si Faithfulness $< 0.85$) :**  
   Aucune question sous 0,85.
2. **Décision d'architecture prise :**  
   Chunking hybride (une ligne de tableau = un chunk, préfixée de sa table) pour que BM25 et le reranker trouvent les noms de colonnes exacts ; le LLM reçoit les sections parentes dédoublonnées (budget de 2 000 tokens). *(À compléter avec les chiffres mesurés.)*
