# Refonte visuelle « Retail Intelligence »

Interface sombre de pilotage BI (Next.js 14 + Tailwind), sans charte ni logo de l'enseigne : seule la mention
« Jeu de données H&M (Kaggle) » apparaît. Tous les chiffres viennent de l'API ; aucun chiffre de démonstration.

| Écran | Route | Données utilisées |
|---|---|---|
| Vue exécutive | `/` | `/api/v1/kpi/summary`, `/api/v1/kpi`, `POST /sql` (catégories, univers, âges, jours), `/api/v1/trends`, `/api/v1/alerts` |
| Copilote IA | `/copilote` | `POST /api/v1/chat/stream` (SSE) : rapport = synthèse, points clés, graphique, tableau, SQL, sources, exécution, relances |
| Data Explorer | `/donnees` | `GET /api/v1/catalog` (nouvelle route), `POST /sql` (volume, aperçu, console en lecture seule) |
| RAG Studio | `/rag-studio` | dernière réponse du Copilote (scores dense / BM25 / RRF / Cross-Encoder) + `/api/v1/metrics/traces` |
| Analytics Lab | `/analytics` | `/api/v1/trends`, `/api/v1/forecast`, `/api/v1/kpi` (canal 1 vs 2), `POST /sql` (fidélité), `/api/v1/alerts` |
| Monitoring | `/monitoring` | `/health`, `/api/v1/metrics`, `/api/v1/metrics/traces` (rafraîchi toutes les 15 s) |
| Réglages | `/reglages` | top-k, détail technique, nouvelle session, `POST /api/v1/cache/invalidate` |

Règles d'affichage : CA en « indice » (jamais en euros), canaux « Canal 1 / Canal 2 » (jamais boutique / en ligne),
stock toujours marqué « simulé », croissance absente = « non définie » (jamais 0 %), périodes incomplètes cerclées.

Côté API : nouvelle route `GET /api/v1/catalog` (app/routers/catalog.py, test tests/test_catalog.py) et en-tête
`X-Admin-Token` autorisé par CORS (vidage du cache depuis Réglages). Le frontend doit être ouvert depuis une origine
listée dans `CORS_ORIGINS` (par défaut `http://localhost:3000`, pas `127.0.0.1:3000`).
