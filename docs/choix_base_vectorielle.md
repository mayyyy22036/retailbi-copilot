# Choix de la base vectorielle — FashionBI-Copilot

> Version S1, à compléter après les premiers benchmarks de la S2.

## Décision

**Qdrant**, en conteneur unique, à côté d'un PostgreSQL 16 qui porte l'entrepôt de ventes.

## Ce que nous indexons

Le corpus vectorisé est volontairement petit : glossaire de KPI, dictionnaire de données et, si le fichier le permet, les descriptions d'articles. Les 31,8 M de transactions restent en SQL, elles ne sont pas vectorisées.

Ordre de grandeur de la mémoire : un vecteur `bge-m3` de 1 024 dimensions en float32 pèse 4 096 octets. Indexer les 105 542 articles représenterait environ 0,43 Go de vecteurs bruts, avant l'index HNSW. Le glossaire seul (quelques milliers de chunks) est négligeable.

## Critères (ceux des slides S1)

| Critère | Qdrant | Milvus | pgvector |
| --- | --- | --- | --- |
| Filtrage par métadonnées | Natif, sur le payload (`type_objet`, `table`, `category`) | Natif | SQL classique, très souple |
| Recherche hybride dense + sparse | Vecteurs sparse pris en charge | Pris en charge | Dense seul ; le lexical passe par la recherche plein texte de PostgreSQL |
| Orchestration locale | **Un seul conteneur** | Plusieurs composants associés en déploiement standalone (à notre connaissance) | Aucun service de plus, mais une charge de plus sur la même base |
| Latence | HNSW en mémoire, API gRPC | HNSW et autres index | HNSW disponible, partage les ressources avec l'entrepôt |
| Cohérence avec le cours | Gabarit de la S2 basé sur Qdrant | Autorisé | Autorisé |

## Pourquoi Qdrant

1. **Séparation des charges.** L'entrepôt de 31,8 M de lignes fera des agrégats lourds. Mettre la recherche vectorielle sur la même instance les ferait se concurrencer. Deux services distincts gardent la latence du retrieval prévisible.
2. **Filtrage sur métadonnées et hybride** : on restreint la recherche par type d'objet ou par table avant le reranking, et on peut combiner dense et sparse.
3. **Simplicité** : une image, un volume, un healthcheck. C'est ce qu'il y a de plus léger à lancer en une commande, et c'est le socle du gabarit de la S2.

## Paramètres de départ

Distance `Cosine`, index HNSW avec des valeurs de départ classiques (`m = 16`, `ef_construct = 100`), à benchmarker en S2-S3 contre le Recall@10 visé (≥ 85 %).

## Risques et plan B

- **Qdrant ou un service de plus à opérer.** Atténué par Docker Compose et un healthcheck.
- **Plan B : pgvector.** Il est déjà dans la stack via PostgreSQL. Si Qdrant posait un problème bloquant, on migre la collection, au prix d'un retrieval lexical moins natif.
