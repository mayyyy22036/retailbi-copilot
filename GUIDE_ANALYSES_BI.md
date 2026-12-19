# Analyses avancées : hausses, prévision, alertes de rupture, explications, évaluation continue

SHOULD HAVE couverts par ce paquet : **US-17** (produits et couleurs en hausse), **US-21** (prévision + backtest),
**US-16** (stock synthétique reproductible + alertes de couverture), **US-22** (le copilote explique une alerte),
**US-11** (évaluation continue Ragas + execution accuracy). Toutes les commandes sont pour **PowerShell**, depuis
la racine du dépôt, `.venv` activé.

## Ce que fait le paquet

| Besoin | Comment | Preuve chiffrée |
|---|---|---|
| Ce qui monte ou baisse, à toute granularité (jour, semaine, mois, trimestre, 28 jours glissants) et sur tout axe (article, couleur, catégorie, famille, rayon, section, univers, motif, canal) | SQL à fonctions de fenêtre (`RANK() OVER`, `SUM() OVER`, `LAG() OVER`), croissance en ventes **par jour** (juste même si les périodes ont des durées différentes), seuil de volume minimal | `scripts/check_trends.py` : 6 classements comparés à une requête de référence écrite autrement |
| Prévoir les ventes (total, article, catégorie, couleur) | Holt-Winters additif, cycle de 7 jours, tendance amortie, paramètres choisis par série sur le passé seul (numpy, aucun modèle lourd) | `scripts/backtest_forecast.py` : MAE modèle contre la base naïve « semaine précédente répétée » |
| Stock (H&M n'en publie pas) | `scripts/generate_stock.py` : graine fixée, colonne `is_synthetic`, empreinte SHA-256 pour prouver qu'on obtient deux fois la même table | deux `--dry-run` = même empreinte |
| Alertes | couverture = stock estimé ÷ ventes prévues par jour ; alerte sous le seuil `ALERT_COVERAGE_DAYS` (7 j par défaut) ; niveaux rupture / critique / alerte | `scripts/run_alerts.py` (requête planifiée) + panneau dans l'interface |
| Explication d'une alerte | réponse en streaming qui cite [1] la requête SQL et ses lignes, [2] la prévision (méthode + erreur du backtest pour cet article), [3] la règle du corpus | visible dans le Source Drawer |
| Évaluation continue | historique `docs/eval_history.jsonl` + tableau `docs/EVAL_CONTINUE.md`, seuils (execution accuracy ≥ 0,80…), job GitHub `eval-continue` | une ligne par exécution |

Les réponses sont **rédigées à partir des chiffres calculés, sans LLM** : aucun chiffre inventé, aucun nom de colonne,
premier mot dès que PostgreSQL a répondu. Dans le chat, les questions de **prévision** et d'**alerte / rupture** sont
traitées par ce paquet ; toutes les autres, dont « en hausse / tendance », restent au moteur Text-to-SQL, qui garde
la mémoire de conversation pour les relances (`text_to_sql.py` non modifié). Les hausses de ce paquet servent
l'API (`GET /api/v1/trends`) et la preuve par requête de référence.

## Fichiers (tous nouveaux, aucun fichier existant écrasé)

```
app/services/analytics/   common.py  forecast.py  trends.py  stock_alerts.py  narrative.py  service.py
app/routers/analytics_v1.py            GET /api/v1/trends, /forecast, /alerts ; POST /api/v1/alerts/explain/stream, /analytics/ask/stream
scripts/  generate_stock.py  check_trends.py  backtest_forecast.py  run_alerts.py  eval_continu.py  patch_analytics.py
tests/    fakes_analytics.py  test_forecast.py  test_trends.py  test_stock_alerts.py  test_analytics_api.py  test_eval_continu.py
data/raw/corpus/regles_alertes_prevision.md     (règles citées par le copilote ; à ingérer avec le reste du corpus)
frontend/lib/analytics.ts  frontend/components/AlertsPanel.tsx
.github/workflows/eval-continue.yml
```

## Étape 0 : branche

```powershell
git status                       # doit être propre
git checkout -b feat/analyses-avancees
```

## Étape 1 : dézipper et ajouter 2 lignes au .env

```powershell
Expand-Archive -Path "$HOME\Downloads\analyses_bi.zip" -DestinationPath . -Force
git status --short               # attendu : uniquement des fichiers nouveaux (??)
Add-Content .env "`nALERT_COVERAGE_DAYS=7`nALERTS_CACHE_SECONDS=900"
```

## Étape 2 : tests (aucun LLM, aucune base)

```powershell
pytest tests/test_forecast.py tests/test_trends.py tests/test_stock_alerts.py tests/test_analytics_api.py tests/test_eval_continu.py -q
ruff check . ; ruff format --check . ; mypy app scripts tests
pytest -q                        # toute la suite : doit rester sous 3 s
```

Attendu ici : **74 passed** (environ 1,5 s), couverture du nouveau code 97 %.

## Étape 3 : brancher les routes et le chat

```powershell
python scripts/patch_analytics.py
```

Attendu : deux lignes `[OK]` (une seconde exécution affiche `[déjà fait]`). Le script garde l'expression du flux
telle qu'elle est (`translate(..., session_id=...)` après patch_session.py, ou `observe(...)` après le paquet
tracing/cache), quel que soit l'ordre d'application. Si la ligne n'est pas trouvée, les routes `/api/v1/...`
marchent quand même ; dans `chat_v1.py`, remplacer `async for packet in <FLUX>:` par :

```python
packets = analytics_chat_hook(body.prompt) if body.mode != "doc" else None
if packets is None:
    packets = <FLUX>
async for packet in packets:
```

avec en haut du fichier `from app.routers.analytics_v1 import chat_hook as analytics_chat_hook`.

## Étape 4 : stock synthétique reproductible (US-16)

```powershell
python scripts/generate_stock.py --dry-run      # noter l'empreinte SHA-256
python scripts/generate_stock.py --dry-run      # même empreinte = reproductible
python scripts/generate_stock.py                # remplace fact_stock (mêmes colonnes, version stock-v2)
```

Mêmes colonnes qu'avant (`date_key` = lundi, `stock_units`, `is_synthetic`, `generator_version`, `seed`) : rien à
changer ailleurs. Si la vue des KPI existe, la rafraîchir ensuite (`python scripts/refresh_kpi.py`).

## Étape 5 : les preuves chiffrées

```powershell
python scripts/check_trends.py        # attendu : 6/6 classements identiques à la référence
python scripts/backtest_forecast.py   # MAE modèle contre naïve : total, catégories, articles
python scripts/run_alerts.py          # nombre d'alertes au dernier jour des données
```

Sur une base d'essai simulée (pas vos données), on obtenait : hausses 6/6 ; MAE total 32,8 contre 35,3 pour la
naïve (−7 %), catégories 5,64 contre 7,14 (−21 %), articles 0,88 contre 1,06 (−16,5 %, le modèle gagne sur 79 %
des articles) ; 76 alertes sur 500 articles. **Vos chiffres seront différents : ce sont eux qu'il faut présenter.**
Ils sont écrits dans `docs/check_trends.json` et `docs/backtest_prevision.json`.

## Étape 6 : API et chat

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000
# dans un 2e terminal :
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/alerts?threshold_days=7&limit=5" | ConvertTo-Json -Depth 4
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/trends?axis=couleur&granularity=mois" | Select-Object -ExpandProperty rows
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/forecast?axis=categorie&value=Trousers&horizon=14" | Select-Object scope, forecast_total, backtest_mae
```

Questions à essayer dans le chat (traitées par ce paquet) :
- « Prévision des ventes de Trousers pour les 2 prochaines semaines »
- « Quels articles risquent une rupture ? » puis « Pourquoi l'article 706016001 est-il en alerte ? » (prendre un numéro de la liste)

Panneau d'alertes dans l'interface (`frontend/components/AlertsPanel.tsx`) : dans `ChatWindow.tsx`, importer
`import { AlertsPanel } from "./AlertsPanel";` et placer `<AlertsPanel onExplain={sendMessage} disabled={isBusy} />`
au-dessus du tableau de bord. « Expliquer » pose la question au chat. Puis `npm run typecheck`.

## Étape 7 : requête planifiée des alertes (tous les jours à 7 h)

```powershell
$repo = (Get-Location).Path
$action = New-ScheduledTaskAction -Execute "$repo\.venv\Scripts\python.exe" -Argument "scripts\run_alerts.py" -WorkingDirectory $repo
Register-ScheduledTask -TaskName "RetailBI - alertes" -Action $action -Trigger (New-ScheduledTaskTrigger -Daily -At 7am)
Start-ScheduledTask -TaskName "RetailBI - alertes"; Get-Content docs\alertes\derniere.json -TotalCount 8
```

L'API recalcule aussi les alertes au plus tous les quarts d'heure (`ALERTS_CACHE_SECONDS`). Ajouter `docs/alertes/`
au `.gitignore` (ce sont des traces locales).

## Étape 8 : évaluation continue (US-11)

Chaque semaine (API lancée, quota LLM disponible) :

```powershell
python scripts/eval_continu.py --run-all        # hausses + backtest + execution accuracy + Ragas, puis consigne
python scripts/eval_continu.py --run-all --skip-ragas   # si le juge est à court de quota
git add docs/eval_history.jsonl docs/EVAL_CONTINUE.md docs/backtest_prevision.json docs/check_trends.json
```

Planification hebdomadaire (lundi 8 h ; l'API doit tourner à ce moment-là) :

```powershell
$action = New-ScheduledTaskAction -Execute "$repo\.venv\Scripts\python.exe" -Argument "scripts\eval_continu.py --run-all" -WorkingDirectory $repo
Register-ScheduledTask -TaskName "RetailBI - evaluation" -Action $action -Trigger (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At 8am)
```

Seuils (modifiables dans le .env) : `EVAL_MIN_EXEC_ACCURACY=0.80`, `EVAL_MIN_FAITHFULNESS=0.80`,
`EVAL_MIN_ANSWER_RELEVANCY=0.70`, baisse tolérée `EVAL_MAX_DROP=0.05`. La CI GitHub (`eval-continue.yml`) ne joint
ni la base ni le LLM : elle vérifie la dernière ligne commitée (seuils, régression, mesure de moins de 14 jours).

## Étape 9 : commit

```powershell
git add app/services/analytics app/routers/analytics_v1.py app/main.py app/routers/chat_v1.py scripts tests data/raw/corpus/regles_alertes_prevision.md frontend .github/workflows/eval-continue.yml GUIDE_ANALYSES_BI.md docs
git commit -m "feat: hausses, prévision, alertes de rupture, explications et évaluation continue (US-11/16/17/21/22)"
git push -u origin feat/analyses-avancees
```

Puis ré-ingérer le corpus (le nouveau document de règles) avec la commande d'ingestion habituelle.

## À dire à l'audit

- Stock **synthétique**, déclaré partout (colonne, réponses, panneau) ; script à graine fixe, empreinte identique.
- La prévision bat la base naïve (chiffres de `backtest_prevision.json`) ; quand elle ne la bat pas pour une série,
  la réponse le dit (« prudence »).
- Le classement des hausses est vérifié par une requête de référence indépendante.
- Les explications ne passent pas par un LLM : tous les chiffres viennent du SQL cité [1] et de la prévision [2].
- Le système prévient, l'humain décide (WON'T HAVE : commande automatique).
