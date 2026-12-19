# Réponses plus intelligentes du copilote — v2 (comparaisons + analyse des résultats)

Paquet de Ranim (branche `feat/reponses-intelligentes`). Il ne touche ni `rag_engine.py`, ni `src/rag_core/`,
ni le corpus, ni les fichiers de la S6 de Lamis. Tout est hors ligne dans les tests (aucun vrai LLM).

## Ce que fait le copilote maintenant

| Question | Avant | Maintenant |
| --- | --- | --- |
| « Quelles catégories rapportent le plus **ce mois-ci** ? » | « Le corpus ne permet pas de conclure » | « ce mois-ci » = dernier mois des données (01-22/09/2020), filtre `date_key` exact |
| « **Top 5** ... dernier mois disponible » | `SQL illisible ... Col: 3` | sortie du LLM nettoyée, 1 024 jetons pour le SQL, 2 corrections ciblées ; 5 lignes |
| « ... ont rapporté **le plus** en septembre 2020 ? » | 50 lignes, « indice de CA 265,0073 » | top 10, nombres arrondis, part du CA en %, « CA » |
| « **Compare** les ventes entre septembre 2020 et août 2020 » | parts de CA sans sens, aucun % de variation | variation en % (« recul de 34,2 % ») ET **variation par jour** (septembre = 22 jours contre 31) |
| « Pourriez-vous **analyser ces résultats** ? » | part en documentation | reprend le résultat précédent (même conversation) et lance une **requête d'approfondissement** par segment ; réponse en 4 blocs : Constat / Ce qui explique l'écart (part de chaque segment dans l'écart) / Points d'attention / À creuser |
| « **Et le mois dernier ?** », « et pour Menswear ? » | question incomprise | reprend la requête précédente avec ce seul changement |
| « Ventes d'**octobre 2020** ? » | requête vide | réponse immédiate : données du 20/09/2018 au 22/09/2020 |

Garde-fous gardés : tous les chiffres (variations, contributions, moyennes par jour) sont **calculés en Python**
et donnés au LLM comme « faits calculés » ; il n'invente aucune cause extérieure (météo, promotions...) ; la
preuve affichée reste la pastille SQL (requête + résultat).

La mémoire de conversation est en mémoire du processus (perdue si uvicorn redémarre) : c'est la version simple
de « l'historique conversationnel » (`models.py`) prévu par le guide du prof.

## Fichiers du zip

| Fichier | État |
| --- | --- |
| `app/services/periods.py` | nouveau en v1, complété (comparaisons) |
| `app/services/conversation.py` | **nouveau** (mémoire par session, détection des suites) |
| `app/services/text_to_sql.py`, `app/services/sql_guard.py` | **remplacés** |
| `scripts/patch_session.py` | **nouveau** : 3 lignes ajoutées dans `app/schemas.py`, `app/main.py`, `app/routers/chat_v1.py` (session_id) |
| `data/text2sql_golden.json` | t01-t22 inchangés ; t23-t28 (v1) ; **t29-t31** (comparaison, « analyse ces résultats », « et le mois dernier ? ») |
| `scripts/eval_text2sql.py`, `scripts/compare_eval.py`, `scripts/bench_sql_extraction.py` | évaluation (suites de conversation, reprise après coupure réseau) |
| `tests/test_followups.py` (+ `test_periods`, `test_smart_answers`, `test_eval_tools`, `test_text_to_sql`) | 157 tests hors ligne |

---

## Étapes (PowerShell, racine du dépôt, `.venv` activé)

Tu as déjà installé la v1 et mesuré l'AVANT (`docs/eval_text2sql_avant.json`, 28 questions) : ne le refais pas.

### 1. Installer la v2

Arrête uvicorn (Ctrl+C), puis :

```powershell
Expand-Archive -Path "$HOME\Downloads\reponses_intelligentes.zip" -DestinationPath "$env:TEMP\ri2" -Force
Copy-Item "$env:TEMP\ri2\*" . -Recurse -Force
python scripts/patch_session.py
python -m pytest -q
```

Attendu : `patch_session.py` affiche 3 lignes `[OK] ...` (ou `[déjà fait]`). Si tu vois `[ÉCHEC]`, rien n'a été
modifié : envoie-moi la ligne. pytest : environ 310 tests, **aucun `failed`**.

### 2. Banc hors ligne de l'extraction du SQL

```powershell
python scripts/bench_sql_extraction.py
```

Attendu : `TOTAL  135/270  270/270` (27 requêtes du golden × 10 formes de sortie). Banc synthétique : il prouve
la robustesse du nettoyage, pas l'exactitude du LLM.

### 3. Essayer dans l'interface

Relance uvicorn (fenêtre 1) puis le frontend. Dans la **même** conversation :

1. `Compare les ventes en unités et en CA entre septembre 2020 et août 2020`
   Attendu : la réponse commence par la variation (« recul de ... % ») et donne la variation par jour.
2. `Analyse ces résultats`
   Attendu : `Type : chiffres (SQL)`, un tableau par groupe de produits avec `units_p1` / `units_p2`, et une
   réponse en 4 blocs (Constat, Ce qui explique l'écart, Points d'attention, À creuser).
3. `Et le mois dernier ?` après `Quelles catégories rapportent le plus ce mois-ci ?`
   Attendu : même classement, sur août 2020.

Si « Analyse ces résultats » répond « Je n'ai pas de résultat précédent » : uvicorn a redémarré entre les deux
questions (la mémoire est perdue), repose la première question.

### 4. Mesure APRÈS et comparaison

```powershell
python scripts/eval_text2sql.py --pause 5
python scripts/compare_eval.py docs/eval_text2sql_avant.json docs/eval_text2sql.json
```

Durée : 6 à 8 minutes (31 questions, dont 2 qui posent d'abord une question de contexte). En cas de coupure
réseau, la question est retentée 15 s plus tard, et le fichier est sauvegardé après chaque question.

`compare_eval.py` affiche les métriques AVANT / APRÈS, les questions gagnées / perdues sur les 28 communes, et
une ligne `Questions nouvelles (après seulement) : x/3 justes (t29, t30, t31)`. L'ancien copilote ne savait pas
faire t29-t31 (pas de mémoire de conversation) : présente-les à part.

- **Exactitude stricte** = mêmes lignes et colonnes que la référence (mesure de la S4).
- **Exactitude tolérante** = colonnes en plus acceptées (le copilote ajoute `part_ca_pct`, `nb_jours`) ; pour les
  classements (t23, t24, t28, t31) on compare l'ordre ; pour t29 les valeurs mesurées ; t30 est juste si une
  requête d'approfondissement est produite sur les deux mêmes périodes.
- Le LLM n'est pas parfaitement reproductible : une question peut passer de OK à FAUX entre deux essais sans
  changement de code (on l'a vu sur t04, t06, t15, t18 entre ta mesure de la S4 et celle de ce midi). Si une
  question est « perdue », relance-la seule : `python scripts/eval_text2sql.py --only t04 --out docs/t04.json`.
  Envoie-moi les blocs « PERDUE » qui se répètent.

Le golden t23-t31 a été écrit par Claude : relis-le avant de présenter les chiffres.

### 5. Qualité et commit

```powershell
ruff format .
ruff check .
mypy app
git add app/services/periods.py app/services/conversation.py app/services/text_to_sql.py app/services/sql_guard.py app/schemas.py app/main.py app/routers/chat_v1.py data/text2sql_golden.json scripts/eval_text2sql.py scripts/compare_eval.py scripts/bench_sql_extraction.py scripts/patch_session.py tests/test_periods.py tests/test_smart_answers.py tests/test_eval_tools.py tests/test_text_to_sql.py tests/test_followups.py docs/eval_text2sql_avant.json docs/eval_text2sql.json
git commit -m "Copilote : comparaisons (variation, par jour), suites de conversation, analyse des résultats"
```

Lamis : `app/schemas.py`, `app/main.py` et `app/routers/chat_v1.py` gagnent chacun une ligne (session_id). Si sa
branche S6 modifie aussi ces fichiers, Git fusionnera sans conflit dans la plupart des cas ; sinon garder les
deux changements.

## Ce qui n'a PAS été testé

- Testé ici : 308 tests sur une copie reconstituée du dépôt (Python 3.11, 1,4 s), ruff + mypy avec la config S6,
  et un essai de bout en bout sur PostgreSQL 16 avec des données **factices** et un LLM **simulé** :
  comparaison août/septembre (variation et par jour calculées), puis « analyse ces résultats » (requête
  d'approfondissement par groupe de produits exécutée sur la base).
- Jamais testé avec le vrai Groq, ta vraie base, ni sous Windows : seuls les chiffres de l'étape 4 comptent.

## Pour l'oral (ce que tu peux dire)

« Le LLM ne calcule rien : Python résout les périodes relatives par rapport à la dernière date de la base,
impose le top N, calcule les variations, les moyennes par jour et la contribution de chaque segment à l'écart ;
le LLM rédige seulement à partir de ces faits exacts, et la requête SQL exécutée reste la preuve affichée.
Mesures : extraction du SQL 135/270 -> 270/270 sur le banc synthétique ; exactitude Text-to-SQL avant / après
sur le golden de 28 questions (+ 3 questions de conversation que l'ancien copilote ne savait pas traiter). »

## Prochaines améliorations possibles (chacune mesurable)

1. Historique en base PostgreSQL (`models.py`, SQLAlchemy async) au lieu de la mémoire du processus.
2. Comparaison « à date » (1er au 22 août contre 1er au 22 septembre) en plus de la moyenne par jour.
3. Résultat vide -> nouvel essai avec un filtre élargi (ex. `'black'` au lieu de `'Black'`).
4. Routage SQL / documentation sans LLM pour les définitions évidentes (un appel LLM de moins, TTFT mesuré).
