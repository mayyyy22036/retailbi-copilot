# Séance 5 : frontend streaming (RetailBI-Copilot) — guide pas à pas

Ce paquet se dézippe **à la racine du dépôt** `retailbi-copilot`. Il ajoute :

| Chemin | Rôle |
| --- | --- |
| `frontend/` | Application Next.js 14 + TypeScript strict + Tailwind (templates du prof adaptés) |
| `frontend/hooks/useChatStream.ts` | Custom Hook SSE : `fetchEventSource` en POST, AbortController (Stop), buffer de tokens + `requestAnimationFrame`, TTFT mesuré dans le navigateur |
| `frontend/components/ChatWindow.tsx` | Chat, curseur clignotant, pastilles `[1]` `[2]` cliquables, bouton Stop, bannière d'étape |
| `frontend/components/SourceDrawer.tsx` | Volet latéral : extrait exact envoyé au LLM, chunk Qdrant, score Cross-Encoder (jauge), scores bruts, copier la référence ; pour le SQL : requête + tableau |
| `frontend/components/AnalyticsDashboard.tsx` | Bandeau : TTFT, latence totale, débit tok/s, confiance RAG (vert ≥ 0,85, ambre ≥ 0,70, rouge), latence par étape |
| `frontend/.env.local.example` | Adresse de l'API (livrable demandé) |
| `app/routers/chat_v1.py` | Route `POST /api/v1/chat/stream` au format du prof (`status`, `sources`, `token`, `done`) branchée sur le service de la S4 |
| `scripts/patch_s5_backend.py` | Branche cette route dans `app/main.py` (2 lignes ajoutées, rien supprimé) |
| `scripts/dev_fake_backend.py` | API **factice** pour travailler l'interface sans LLM (quota Groq) : ne jamais présenter ses chiffres |
| `tests/test_chat_v1.py` | 22 tests hors ligne de la route (faux LLM, < 1 s) |
| `docs/README_S5.md` | Section à coller dans le `README.md` (captures à faire chez vous) |

Pourquoi une nouvelle route : le hook du prof attend `{"type":"token","content":...}` sur `/api/v1/chat/stream` avec le
corps `{prompt, session_id, top_k}`, alors que l'API de la S4 (Lamis) envoie `token.text` sur `/chat/stream`.
La nouvelle route **traduit** les événements de la S4 sans rien recalculer ; `/chat/stream` reste inchangée.

---

## Étape 0 — Node.js (une seule fois)

```powershell
node -v
npm -v
```

Attendu : `v20.x` ou `v22.x`, et un numéro pour npm. Si « node n'est pas reconnu » :

```powershell
winget install OpenJS.NodeJS.LTS
```

Puis **fermez et rouvrez PowerShell** et relancez `node -v`.

## Étape 1 — Branche et dézippage

```powershell
cd "C:\Users\Mega Pc\Desktop\federateur bi data\retailbi-copilot"
git checkout main
git pull
git checkout -b feat/s5-frontend
Expand-Archive -Path "$HOME\Downloads\seance5.zip" -DestinationPath . -Force
dir frontend
```

Attendu : `dir frontend` liste `app`, `components`, `hooks`, `lib`, `package.json`, `package-lock.json`...

## Étape 2 — Brancher la route côté API + tests

```powershell
.\.venv\Scripts\Activate.ps1
python scripts/patch_s5_backend.py
python -m pytest tests/test_chat_v1.py -q
python -m pytest tests -q
```

Attendu :

```
[OK] app/main.py : route /api/v1/chat/stream ajoutée
[OK] app/services/text_to_sql.py : parent_id ajouté aux chunks
22 passed
```

puis toute la suite verte (le nombre dépend de ce que vous avez déjà : 22 de plus qu'avant).
Si le script dit `[ATTENTION] ligne attendue introuvable`, envoyez-moi la sortie : les citations marcheront quand même,
mais la correspondance `[n]` → chunk sera moins exacte.

## Étape 3 — Installer le frontend

```powershell
cd frontend
Copy-Item .env.local.example .env.local
npm ci
npm run typecheck
npm run lint
cd ..
```

Attendu : `npm ci` finit par `added ... packages` (1 à 3 min) ; `typecheck` n'affiche **aucune** erreur ;
`lint` affiche `✔ No ESLint warnings or errors`. Les avertissements `npm warn deprecated` sont normaux.

## Étape 4 — Essai de l'interface avec l'API factice (aucun quota consommé)

Fenêtre PowerShell **1** (racine du dépôt, `.venv` activé) :

```powershell
python scripts/dev_fake_backend.py
```

Fenêtre PowerShell **2** :

```powershell
cd "C:\Users\Mega Pc\Desktop\federateur bi data\retailbi-copilot\frontend"
npm run dev
```

Ouvrez **http://localhost:3000** (pas 127.0.0.1:3000, voir dépannage). Vérifiez :
1. Cliquez la 1re question d'exemple : bannière « Recherche hybride... », puis texte mot par mot avec curseur bleu.
2. Cliquez une pastille `1` dans le texte : le volet s'ouvre à droite (score, chunk, extrait). `Échap` le ferme.
3. Posez une autre question et cliquez **Stop** pendant la frappe : « Génération interrompue », et dans la fenêtre 1
   apparaît `Stop : client déconnecté, génération annulée`.
4. Posez « Quelles couleurs se vendent le plus ? » : pastille `SQL` en fin de réponse, tableau dépliable.

Tous les textes commencent par `[DÉMO]` : c'est normal, rien n'est réel. Arrêtez la fenêtre 1 avec `Ctrl+C`.

## Étape 5 — Avec la vraie API (à faire avant l'audit)

Docker Desktop lancé, puis à la racine du dépôt :

```powershell
docker compose up -d
docker compose ps
```

Fenêtre **1** (`.venv` activé) :

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Attendez `Moteur RAG prêt.` (chargement de bge-m3 et du reranker, ~30 s). Fenêtre **2** : `npm run dev` dans
`frontend`, puis http://localhost:3000. La pastille en haut à droite doit dire **API prête** (survolez-la pour le détail).

Posez les 3 questions d'exemple et **envoyez-moi** : une capture du bandeau pour chacune (TTFT, latence totale,
confiance) et ce qui vous semble faux. Chaque question coûte 2 appels LLM (SQL puis réponse) : gardez le quota Groq.

## Étape 6 — Captures et README (livrable S6)

Avec la vraie API : `Win + Maj + S` pour capturer, enregistrez dans `docs\captures\` sous ces noms :

| Fichier | Ce qu'on doit voir |
| --- | --- |
| `s5_streaming.png` | une réponse en cours avec le curseur et la bannière d'étape |
| `s5_drawer.png` | le volet ouvert sur une citation (score + extrait) |
| `s5_sql.png` | une réponse chiffrée avec la pastille SQL ou le volet SQL ouvert |
| `s5_stop.png` | une réponse interrompue (« Génération interrompue ») |
| `s5_telemetrie.png` | le bandeau avec « Latence par étape » déplié |

Annotez-les (flèches, encadrés) dans Paint ou l'outil Capture. Puis collez le contenu de `docs\README_S5.md`
dans votre `README.md` et remplacez les `À MESURER` par vos chiffres réels.

## Étape 7 — Commit et push

```powershell
cd "C:\Users\Mega Pc\Desktop\federateur bi data\retailbi-copilot"
git status
```

Vérifiez qu'il n'y a **ni** `frontend/node_modules` **ni** `frontend/.env.local` **ni** `.env` dans la liste
(secret commité = -3 points). Puis :

```powershell
git add frontend app/routers app/main.py app/services/text_to_sql.py scripts/patch_s5_backend.py scripts/dev_fake_backend.py tests/test_chat_v1.py docs README.md
git commit -m "feat(s5): frontend Next.js streaming SSE, Source Drawer, telemetrie + route /api/v1/chat/stream"
git push -u origin feat/s5-frontend
```

Puis sur GitHub : Pull request `feat/s5-frontend` → `main`, et fusion (le prof demande le livrable sur `main`).

---

## Déroulé du flash-audit (5 min)

| Minute | À faire | À dire |
| --- | --- | --- |
| 1 | Poser « Comment définit-on le panier moyen dans ce projet ? » | « Le flux SSE arrive en POST via fetch-event-source ; la bannière montre l'étape côté serveur, puis les tokens s'affichent avec le curseur. » |
| 2 | Poser une question chiffrée et cliquer **Stop** pendant « Recherche hybride... » ou « Analyse de la question » | « AbortController coupe la connexion ; l'API voit la déconnexion et annule la génération : la console uvicorn l'affiche. Aucun appel LLM inutile. » (Groq écrit très vite : cliquez Stop pendant la recherche, c'est là qu'on a le temps.) |
| 3 | Cliquer la pastille `1` dans le texte | « [1] correspond à l'extrait n° 1 du prompt. Le volet montre l'extrait exact envoyé au LLM, le chunk retrouvé dans Qdrant et le score Cross-Encoder, avec les scores bruts dense, BM25 et RRF. » |
| 4 | Montrer le bandeau, déplier « Latence par étape » | « TTFT mesuré dans le navigateur (ce que voit l'utilisatrice) et TTFT de l'API ; la confiance est la moyenne des scores Cross-Encoder des extraits cités, avec les seuils 0,85 / 0,70 des slides. Le reranker est l'étape la plus lente sur notre CPU. » |
| 5 | Questions | voir ci-dessous |

## Questions probables et réponses

- **Pourquoi pas `EventSource` ?** Il ne fait que du GET sans corps ni en-têtes ; il faut un POST JSON. `fetch-event-source`
  le permet et accepte un `AbortSignal`.
- **Re-renders ?** Les tokens sont accumulés dans un `useRef` (pas d'état) et versés dans React au plus une fois par image
  avec `requestAnimationFrame`. Les bulles sont en `React.memo` : seule la bulle active est re-rendue.
- **`openWhenHidden: true` ?** Sinon la librairie ferme le flux quand l'onglet passe en arrière-plan et **renvoie le POST**
  au retour : la question serait posée deux fois au LLM.
- **Pas de reconnexion automatique ?** `onerror` relance l'erreur : on ne renvoie jamais une question au LLM sans le dire.
  L'erreur s'affiche avec un bouton Réessayer.
- **Typage ?** `strict` + `noUncheckedIndexedAccess` ; les paquets sont une union discriminée sur `type`, et `JSON.parse`
  est validé (`lib/sse.ts`) au lieu d'être utilisé en `any`.
- **Score normalisé ?** sentence-transformers applique déjà une sigmoïde à bge-reranker-base (valeur entre 0 et 1) ; si un
  modèle renvoyait des logits, l'API applique la sigmoïde (`normalize_score`, testé).
- **Réponse chiffrée sans [n] ?** Sa preuve est la requête : pastille `SQL` qui ouvre la requête validée et les lignes.
- **Écarts avec les templates du prof :** même route, même corps, mêmes paquets ; en plus `sql`, `rows`, `error` ; pas de
  `alert()` dans le volet (bouton « Copier la référence ») ; `react-markdown` et `recharts` retirés car non utilisés.

## Ce qui n'a pas été vérifié

- Testé ici sous Linux avec l'API factice et Chrome : streaming, volet, Stop (annulation vue côté serveur), erreur API
  éteinte. **Jamais testé** avec le vrai RAG, Groq ou PostgreSQL, ni sous Windows : les chiffres réels viennent de vous.
- Les scores réels de bge-reranker-base sur notre corpus français peuvent être bas (badge « Faible ») : c'est une mesure,
  pas un bug ; à commenter honnêtement si ça arrive.

## Dépannage

| Symptôme | Cause probable | Correction |
| --- | --- | --- |
| « API injoignable » dans le chat | uvicorn pas lancé, ou autre port | Fenêtre 1 : `uvicorn app.main:app --host 127.0.0.1 --port 8000` |
| Erreur CORS dans la console (F12) | page ouverte sur `127.0.0.1:3000` | Ouvrir `http://localhost:3000`, ou ajouter `CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000` au `.env` et relancer uvicorn |
| `HTTP 404` | route pas branchée | Relancer `python scripts/patch_s5_backend.py` puis uvicorn |
| `HTTP 503 : Moteur indisponible` | Qdrant arrêté ou modèle non chargé | `docker compose ps`, puis relancer uvicorn |
| `[llm] LLM indisponible : ... 429` | quota Groq | Attendre ; travailler l'interface avec `dev_fake_backend.py` |
| `npm.ps1 ne peut pas être chargé` | politique d'exécution | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` puis rouvrir PowerShell |
| `Port 3000 is in use` | ancien `npm run dev` ouvert | Fermer l'autre fenêtre, ou `npx next dev -p 3001` (et ajouter ce port à `CORS_ORIGINS`) |
| Modification de `.env.local` sans effet | lu au démarrage | Arrêter `npm run dev` (`Ctrl+C`) et relancer |
