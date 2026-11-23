# Démo Séance 2 (H3) — script de 4 minutes

## Avant la démo (à préparer)
```bash
cp .env.example .env            # remplir les mots de passe
docker compose up -d qdrant     # attendre "healthy"
pip install -r requirements-ingest.txt
python scripts/ingest.py --recreate
python scripts/benchmark_chunking.py --embedder BAAI/bge-m3 --out docs/benchmark_chunking.md
```

## Déroulé
| Temps | Action | Message clé |
| --- | --- | --- |
| 0:00–1:00 | Présenter le corpus (3 documents, ~43 chunks) et le chunking Parent-Document 128/1024 | Les chunks de 128 tokens sont précis ; le parent (section) donne le contexte complet au LLM. Tableaux : en-tête répété, lignes jamais coupées. |
| 1:00–2:00 | `docker compose ps` puis dashboard `http://localhost:6333/dashboard` | Collection `fashionbi_docs`, Cosine, HNSW m=16 / ef_construct=100, payload indexé. |
| 2:00–3:00 | `python scripts/search_test.py -q "Comment calcule-t-on le panier moyen ?"` puis avec `--category dictionnaire` | Top-5, score cosinus, source/section ; le filtre restreint la recherche. |
| 3:00–4:00 | Tableau `docs/benchmark_chunking.md` | Comparer Recall@5, Hasard@5 et volume de contexte entre stratégies. |

## Questions probables
- **HNSW** : graphe hiérarchique de voisins ; `m` = liens par nœud (mémoire ↑, rappel ↑) ; `ef_construct` = qualité de construction ; `ef` = qualité à la recherche.
- **Mémoire** : bge-m3 = 1024 dimensions × 4 octets ≈ 4 Ko par vecteur ; 1 M de chunks ≈ 4 Go de vecteurs + graphe HNSW.
- **Cosine vs dot** : vecteurs normalisés → équivalents ; cosinus ignore la norme.
- **Taille de chunk** : trop petit = contexte perdu ; trop grand = bruit et coût LLM, d'où Parent-Document.
- **Idempotence** : ID de point = UUID5 déterministe, relancer ne crée pas de doublons.
- **Limites** : 10 questions ⇒ 1 question = 10 points ; corpus petit ; tokens approximés.
