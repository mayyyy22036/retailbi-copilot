## Interface web (séance 5) : streaming, sources et télémétrie

Application Next.js 14 (TypeScript strict, Tailwind) dans `frontend/`. Elle consomme le flux SSE de
`POST /api/v1/chat/stream` avec `@microsoft/fetch-event-source`.

### Lancer

```powershell
# fenêtre 1 : API (racine du dépôt, .venv activé, Docker lancé)
uvicorn app.main:app --host 127.0.0.1 --port 8000
# fenêtre 2 : interface
cd frontend
Copy-Item .env.local.example .env.local   # une seule fois
npm ci                                    # une seule fois
npm run dev                               # http://localhost:3000
```

### Fonctionnalités

| Exigence | Réalisation |
| --- | --- |
| Streaming token par token | Hook `useChatStream` : POST + SSE, tokens bufferisés dans un `useRef` et rendus au plus une fois par image (`requestAnimationFrame`), curseur `animate-pulse` |
| Bouton Stop | `AbortController` : la connexion est coupée, l'API détecte la déconnexion et annule la génération |
| Citations interactives | Les `[n]` de la réponse deviennent des pastilles colorées selon le score ; une pastille `SQL` pour les réponses chiffrées |
| Source Drawer | Extrait exact envoyé au LLM, chunk Qdrant, score Cross-Encoder normalisé (jauge), scores dense / BM25 / RRF, copie de la référence ; requête SQL validée + résultat |
| Télémétrie | TTFT (navigateur et API), latence totale, débit tok/s, confiance moyenne (seuils 0,85 / 0,70), latence par étape |
| Erreurs réseau | Message clair (API injoignable, HTTP 4xx/5xx, erreur LLM ou SQL) et bouton Réessayer ; pas de reconnexion silencieuse |

### Captures

![Streaming en cours](docs/captures/s5_streaming.png)
*Bannière d'étape puis tokens avec curseur.*

![Source Drawer](docs/captures/s5_drawer.png)
*Clic sur la pastille [1] : extrait, chunk et score Cross-Encoder.*

![Réponse chiffrée](docs/captures/s5_sql.png)
*Pastille SQL : requête validée exécutée en lecture seule et résultat.*

![Interruption](docs/captures/s5_stop.png)
*Bouton Stop : connexion coupée sans erreur.*

![Télémétrie](docs/captures/s5_telemetrie.png)
*TTFT, latence totale, confiance et latence par étape.*

### Mesures (machine de développement, CPU)

| Question | TTFT navigateur | Latence totale | Confiance |
| --- | --- | --- | --- |
| Panier moyen (définition) | À MESURER | À MESURER | À MESURER |
| Top 5 couleurs (SQL) | À MESURER | À MESURER | À MESURER |
| Marge brute (non calculable) | À MESURER | À MESURER | À MESURER |
