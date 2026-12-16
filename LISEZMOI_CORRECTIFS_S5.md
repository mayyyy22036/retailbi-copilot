# Correctifs S5 avant l'audit (d'après les captures du 16/12)

À dézipper à la racine du dépôt, **par-dessus** `seance5.zip` (les fichiers du même nom sont remplacés).

| Constat sur vos captures | Cause | Correctif |
| --- | --- | --- |
| Confiance 4 %, pastilles à 0-6 % même sur le bon extrait (« Marge brute — non calculable » : 6 %) | bge-reranker-base est entraîné surtout en anglais et en chinois : sur notre corpus français il **classe** bien (le bon extrait est 1er) mais ses scores absolus sont très bas | `scripts/calibrate_confidence.py` apprend une calibration de Platt sur le golden ; l'API l'applique (`app/services/confidence.py`). L'ordre ne change jamais ; le score brut reste visible dans le volet |
| Réponse chiffrée avec « Confiance » basse | la preuve d'un chiffre est la requête SQL, pas les extraits | Le bandeau affiche « Preuve : requête SQL exécutée » pour les réponses SQL |
| La réponse « panier moyen » cite `customer_id` et `t_dat` | `glossaire_kpi.md` n'avait pas été aligné sur le schéma `retail` (seul le dictionnaire l'avait été le 15/12) | `scripts/maj_corpus_s5.py` remplace 3 passages du glossaire et 2 des règles métier, puis ré-ingestion |
| Pas de visuel BI pour les chiffres (demande du 16/12) | — | Graphique automatique sous chaque réponse SQL : barres triées (catégories) ou courbe survolable (semaines, mois...), sélecteur de mesure, aussi dans le volet SQL (`frontend/lib/chart.ts`, `frontend/components/SqlChart.tsx`) |
| TTFT 4 à 7 s | à mesurer : dépliez « Latence par étape » | rien de modifié tant qu'on n'a pas le détail |

## Étapes (PowerShell, racine du dépôt, `.venv` activé)

Arrêtez d'abord uvicorn et `npm run dev` (`Ctrl+C` dans leurs fenêtres).

```powershell
cd "C:\Users\Mega Pc\Desktop\federateur bi data\retailbi-copilot"
.\.venv\Scripts\Activate.ps1
Expand-Archive -Path "$HOME\Downloads\seance5_correctifs.zip" -DestinationPath . -Force
python -m pytest tests/test_chat_v1.py tests/test_confidence.py -q
```

Attendu : `30 passed`.

### 1. Corpus

```powershell
python scripts/maj_corpus_s5.py
python scripts/maj_corpus_s5.py --apply
python scripts/ingest.py --strategy hybrid --recreate
python scripts/demo_rerank.py
```

Attendu : 5 lignes `[à faire]` puis 5 lignes `[OK]`, sans `[ATTENTION]` ; l'ingestion annonce environ 97 chunks ;
`demo_rerank` doit garder Hit@1 / R@5 / MRR comme avant (100 % / 100 % / 1,00). Si un chiffre baisse, envoyez-moi la sortie.

### 2. Calibration de la confiance (~1 min, aucun appel LLM)

```powershell
python scripts/calibrate_confidence.py
```

**Envoyez-moi toute la sortie.** Lignes importantes : `AUC du reranker` (proche de 1 = il sépare bien les bons extraits
des mauvais), les médianes calibrées, et le tableau par question. Le fichier `data/confidence_calibration.json` est créé
(il ne contient aucun secret : il se commite).

### 3. Vérifier dans l'interface

D'abord, dans `frontend` : `npm run typecheck` (aucune erreur attendue).

Fenêtre 1 : `uvicorn app.main:app --host 127.0.0.1 --port 8000` ; fenêtre 2 : `cd frontend` puis `npm run dev`.
Reposez les 3 questions, plus une question dans le temps, par exemple « Combien d'unités vendues par semaine sur les 8 dernières semaines ? » (courbe attendue), et envoyez les captures, **avec « Latence par étape (API) » déplié** pour au moins une.
Le volet d'une citation doit afficher « Pertinence Cross-Encoder (calibrée sur le golden) ».

## Ce que vous pouvez dire à l'audit

« Le score brut du reranker n'est pas une probabilité : bge-reranker-base est faible en français en absolu mais classe
bien. On l'a calibré par régression de Platt sur notre golden (n paires, AUC = …). La transformation est croissante,
elle ne change pas le classement ; le score brut reste affiché dans le volet. Limite : golden de 15 questions rédigé
par nous, calibration indicative. »

## Pas vérifié ici

Testé avec un faux reranker et de faux scores seulement (30 tests, build TypeScript OK, interface vérifiée avec l'API
factice). Les vrais chiffres de calibration viennent de votre machine.
