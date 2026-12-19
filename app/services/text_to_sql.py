"""Text-to-SQL de RetailBI-Copilot : question -> contexte RAG -> SQL -> validation -> exécution -> réponse.

Le service produit une suite d'événements (diffusés en SSE par l'API) :
  retrieval -> sql -> rows -> token (x N) -> done      (question chiffrée)
  retrieval -> token (x N) -> done                     (question de définition : réponse RAG seule)
  ... -> error                                         (SQL refusé 3 fois, base indisponible, LLM en erreur)

Améliorations « réponses plus intelligentes » (après la S5) :
  - périodes relatives (« ce mois-ci », « la semaine dernière ») traduites en bornes date_key exactes à partir
    de la dernière date de vente de la base (app/services/periods.py) ; période hors données -> réponse directe ;
  - sortie du LLM nettoyée (bloc ``` non fermé, préambule, explication après la requête, balises <think>) ;
  - correction guidée : message d'erreur précis, colonne proche suggérée, 2 corrections au lieu d'une ;
  - « top N » respecté (LIMIT ramené à N), classement sans nombre -> top 10 ;
  - réponse : nombres arrondis AVANT le LLM, faits calculés en Python (écart 1er/2e, part du total, évolution),
    période et unité annoncées une seule fois.

Tout est injectable (retrieve, llm, executor) : les tests remplacent le LLM et la base par des faux.
"""

from __future__ import annotations

import asyncio
import copy
import datetime as dt
import decimal
import difflib
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from app.services.analysis import (
    CATALOG_SQL,
    SERIES_MAX_ROWS,
    AnalysisPlan,
    compute_plan_facts,
    drill_plan,
    plan_question,
    preview_rows,
    render_sql,
    scope_text,
    set_value_catalog,
)
from app.services.conversation import STORE, Turn, is_analysis_request, is_elliptic_followup, refers_to_previous
from app.services.glossary import NaturalStream, column_label, column_labels, humanize
from app.services.periods import (
    DataCalendar,
    Period,
    comparison_hint,
    previous_period,
    requested_top_n,
    resolve_comparison,
    resolve_period,
)
from app.services.schema_catalog import COLUMN_NAMES, schema_prompt
from app.services.sql_guard import DEFAULT_MAX_ROWS, SQLValidationError, ValidatedSQL, validate_sql

logger = logging.getLogger("retailbi.text_to_sql")

NO_SQL = "AUCUNE_REQUETE"
NO_ANSWER = "Le corpus ne permet pas de conclure."
MAX_ROWS_TO_LLM = 30
MAX_ATTEMPTS = 3  # 1 essai + 2 corrections si le SQL est refusé ou échoue
SQL_MAX_TOKENS = 1024  # le client S3 est réglé à 500 jetons : une requête avec CTE pouvait être coupée
ANSWER_MAX_TOKENS = 2048  # réponse rédigée / analyse : 500 jetons coupaient le texte (surtout avec un modèle
# « à raisonnement » comme gpt-oss, dont la réflexion cachée consomme aussi ces jetons)


class LLM(Protocol):
    def stream(self, messages: list[dict]) -> AsyncIterator[str]: ...


class SQLExecutor(Protocol):
    async def run(self, sql: str) -> tuple[list[str], list[list[Any]]]: ...


RetrieveFn = Callable[[str], Awaitable[dict]]
"""Renvoie {"chunks": [{"chunk_id", "section", "scores"}], "contexts": [str], "timings": {...}}."""


SQL_RULES = f"""Consignes :
1. Réponds UNIQUEMENT par la requête, dans un bloc ```sql ... ``` FERMÉ, sans explication ni commentaire SQL.
2. Une seule requête SELECT (WITH autorisé). Jamais INSERT, UPDATE, DELETE, DDL ni fonction système.
3. Utilise SEULEMENT les tables et colonnes ci-dessus. Les extraits du corpus peuvent citer les colonnes des
   fichiers CSV d'origine (customer_id, t_dat, sales_channel_id...) : elles N'EXISTENT PAS dans la base.
4. Toujours un ORDER BY pertinent et un LIMIT. « Top N », « les N ... les plus » : LIMIT N exactement.
   Classement sans nombre (« le plus », « principales ») : LIMIT 10. Série dans le temps : LIMIT 200 au plus.
5. Noms de colonnes clairs en snake_case (units, ca, part_ca_pct, panier_moyen...). Montants : round(..., 2) ;
   pourcentages : round(..., 1).
6. Pour un classement de segments sur UNE période (CA ou unités), ajoute la part du total en %, calculée AVANT
   le LIMIT : round(100.0 * sum(f.price) / sum(sum(f.price)) OVER (), 1) AS part_ca_pct. Jamais de part en %
   pour une série dans le temps ni pour une comparaison de périodes.
7. « Catégorie (de produits) » = product_type_name, sauf précision (groupe = product_group_name,
   famille = garment_group_name, département = department_name).
8. Périodes : si le message donne une « Période demandée » ou une « Comparaison demandée », utilise EXACTEMENT
   ses filtres date_key BETWEEN et la colonne periode indiquée.
   N'utilise jamais CURRENT_DATE, now() ni la date réelle : les données s'arrêtent avant aujourd'hui.
10. Si le message donne une « Conversation », la question est une SUITE : appuie-toi sur la requête précédente.
9. Réponds exactement {NO_SQL} seulement si la question ne demande aucun chiffre tiré des données
   (définition, méthode, hors sujet) ou si l'indicateur n'est pas calculable (marge brute, taux de retour).
   Une question chiffrée sur une période relative (« ce mois-ci ») EST une question chiffrée."""

FEW_SHOT = """Exemples (format attendu) :

Question : Quels groupes d'index rapportent le plus en août 2019 ?
Période demandée : août 2019. Filtre à utiliser : date_key BETWEEN 20190801 AND 20190831.
```sql
SELECT a.index_group_name, round(sum(f.price), 2) AS ca,
       round(100.0 * sum(f.price) / sum(sum(f.price)) OVER (), 1) AS part_ca_pct
FROM fact_sales f JOIN dim_article a USING (article_id)
WHERE f.date_key BETWEEN 20190801 AND 20190831
GROUP BY 1 ORDER BY ca DESC LIMIT 10
```

Question : Comment évoluent chaque semaine les unités vendues de robes (Dress) entre le 2019-06-03 et le 2019-06-30 ?
```sql
SELECT d.week_start_date, count(*) AS units
FROM fact_sales f JOIN dim_article a USING (article_id) JOIN dim_date d USING (date_key)
WHERE a.product_type_name = 'Dress' AND f.date_key BETWEEN 20190603 AND 20190630
GROUP BY 1 ORDER BY 1 LIMIT 200
```"""


def sql_system_prompt(calendar: DataCalendar | None = None) -> str:
    calendar = calendar or DataCalendar.default()
    return (
        f"Tu traduis des questions de category managers en UNE requête SQL PostgreSQL.\n\n{schema_prompt()}\n\n"
        f"Calendrier des données : {calendar.prompt_line()}\n\n{SQL_RULES}\n\n{FEW_SHOT}"
    )


SQL_SYSTEM_PROMPT = sql_system_prompt()  # compatibilité (calendrier par défaut)

NATURAL_LANGUAGE = """Langage : tu parles à une responsable de catégorie, pas à un informaticien. N'écris JAMAIS de nom
de colonne, de table ni de code (pas de « units », « colour_group_name », « fact_sales », « date_key », « P1 »), ni
de sigle : écris « chiffre d'affaires » (jamais « CA »), « articles vendus », « couleur », « type de produit »,
« rayon », « tranche d'âge ». Les colonnes du tableau te sont données déjà traduites : réutilise ces mots."""

ANSWER_SYSTEM_PROMPT = """Tu es le copilote BI d'une responsable de catégorie (mode). Tu rédiges une VRAIE réponse
d'analyste, claire et naturelle, à partir de l'analyse déjà calculée (« Analyse réalisée »), des « Faits calculés »
et d'un aperçu du résultat.
Structure (90 à 160 mots, phrases complètes, paragraphes séparés par une ligne vide) :
1. Une phrase de réponse directe, en **gras** : le premier du classement avec son chiffre, la tendance de la
   série, ou la variation principale.
2. Un paragraphe avec les chiffres clés (les 3 premiers et leurs parts, l'écart entre le 1er et le 2e, le pic et le
   creux d'une série, la plus forte hausse ou baisse d'une période à l'autre ; pour deux périodes de durées
   différentes, la variation PAR JOUR, en disant que c'est la comparaison juste).
3. Un paragraphe « Lecture : » qui dit ce que ces chiffres signifient pour le métier (concentration, dépendance à
   quelques segments, saisonnalité, dynamique), sans inventer de cause.
4. Une ligne « Pour aller plus loin : » avec UNE question précise que l'utilisateur peut poser ensuite au copilote
   (ex. « Et d'une semaine à l'autre ? », « Compare avec le mois précédent », « Analyse ces résultats »).
5. Une dernière ligne « Périmètre : » : la période analysée telle qu'elle est fournie ; s'il y a des montants,
   « montants en indice de prix (pas en euros) ».
Règles strictes :
- N'utilise que les chiffres des faits calculés et de l'aperçu, recopiés tels qu'ils sont écrits (déjà arrondis,
  virgule décimale). Ne refais aucun calcul. N'invente aucun chiffre, aucune cause, aucune tendance.
- Les faits calculés portent sur TOUTES les lignes : ne dis jamais que les données s'arrêtent à la fin de
  l'aperçu. Si un fait signale des périodes incomplètes ou un résultat tronqué, dis-le simplement.
- Jamais « € », « euros » ni « k€ » : les montants sont un indice de prix.
- Les canaux 1 et 2 ne sont pas documentés : ne les appelle jamais boutique ou en ligne.
- Si le résultat est vide, dis-le et rappelle la période couverte par les données.
- {{NATURAL_LANGUAGE}}
- Français.""".replace("{{NATURAL_LANGUAGE}}", NATURAL_LANGUAGE.replace("\n", " "))

ANALYSIS_SYSTEM_PROMPT = """Tu es RetailBI-Copilot, analyste BI senior d'une category manager. On te demande
d'ANALYSER un résultat déjà affiché. Tu disposes du résultat précédent, d'une requête d'approfondissement
exécutée sur la base (décomposition par segment) et de faits calculés exacts.
Format (Markdown, 120 à 200 mots) :
**Constat** : 1 à 2 phrases avec la variation ou le chiffre clé (reprends les faits calculés).
**Ce qui explique l'écart** : 2 à 4 lignes commençant par « • » ; chacune nomme un segment, son évolution en % et sa part de l'écart
total, recopiées des faits calculés.
**Points d'attention** : seulement ceux qui s'appliquent : période incomplète (comparer par jour), stock
synthétique, prix normalisés H&M (pas des euros), échantillon de 5 % des clients.
**À creuser** : 2 questions précises que la category manager peut poser ensuite au copilote.
Règles strictes : n'utilise que les chiffres fournis ; ne refais aucun calcul ; n'invente aucune cause extérieure
(météo, promotions, concurrence, rentrée...) : ces informations ne sont pas dans les données, dis-le si on te
demande « pourquoi ». Montants : « chiffre d'affaires » en indice de prix, jamais « € », « euros » ni « k€ ». Les
canaux 1 et 2 ne sont pas documentés. Phrases complètes. Français.
""" + NATURAL_LANGUAGE

DOC_SYSTEM_PROMPT = f"""Tu es RetailBI-Copilot. Réponds uniquement à partir des extraits numérotés.
Si les extraits ne parlent pas du sujet, réponds seulement : « {NO_ANSWER} ».
Si un extrait dit qu'un indicateur n'est pas calculable, dis-le et donne la raison écrite.
Termine chaque phrase par sa source entre crochets, par exemple [1]. Français, 3 phrases maximum.
Explique en mots du métier : les extraits citent des noms de tables et de colonnes (fact_sales, date_key, price...),
toi tu dis « les ventes », « la date », « le prix ». Jamais « CA » : « chiffre d'affaires »."""

# Indices qu'une question demande un chiffre (relance si le LLM répond AUCUNE_REQUETE sur une période).
_QUANT_RE = re.compile(
    r"combien|\btop\b|le plus|les plus|le moins|rapport|vend|vente|chiffre d.affaires|\bca\b|"
    r"unit|part\b|evolu|nombre|total|panier|classement|meilleur|progress|baisse|hausse",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- #
# Nettoyage de la sortie du LLM
# --------------------------------------------------------------------------- #
_THINK_RE = re.compile(r"<think>.*?(?:</think>|\Z)", re.IGNORECASE | re.DOTALL)
_FENCE_RE = re.compile(r"(```|~~~)[ \t]*([A-Za-z]*)[ \t]*\r?\n?(.*?)(?:\1|\Z)", re.DOTALL)
_SQL_START_LINE_RE = re.compile(r"^[ \t]*(?:SQL\s*:\s*)?(WITH|SELECT)\b", re.IGNORECASE | re.MULTILINE)
_SQL_START_ANY_RE = re.compile(r"\b(WITH\s+\w+\s+AS\s*\(|SELECT)\b", re.IGNORECASE)
_PROSE_LINE_RE = re.compile(
    r"^\s*(\*\*|#{1,6}\s|>\s|Cette |Ce |Cela |Ici|Explication|Note|Remarque|Here|This |"
    r"The |Voici|J'ai|Je |La requête|Le résultat|Elle |Il )",
    re.IGNORECASE,
)
_SQL_LINE_START_RE = re.compile(
    r"^\s*(SELECT|FROM|WHERE|GROUP|ORDER|LIMIT|OFFSET|HAVING|JOIN|LEFT|RIGHT|INNER|FULL|CROSS|ON|USING|AND|OR|NOT|"
    r"UNION|INTERSECT|EXCEPT|WITH|AS|CASE|WHEN|THEN|ELSE|END|OVER|PARTITION|WINDOW|FILTER|[(),]|--|[a-z_][\w.]*\s*"
    r"([,()=<>+\-*/]|AS\b|$))",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SQLExtraction:
    sql: str | None  # requête nettoyée, ou None si AUCUNE_REQUETE
    unclosed_fence: bool  # bloc ``` ouvert mais jamais fermé : réponse probablement coupée
    cleaned: bool  # du texte autour de la requête a été retiré


def _cut_trailing_prose(sql: str) -> str:
    """Garde la requête et coupe l'explication éventuelle qui suit (point-virgule, ligne de prose)."""
    in_quote = False
    for i, ch in enumerate(sql):
        if ch == "'":
            in_quote = not in_quote
        elif ch == ";" and not in_quote:
            return sql[:i]
    kept: list[str] = []
    blank_before = False
    for line in sql.splitlines():
        if not line.strip():
            blank_before = True
            kept.append(line)
            continue
        if kept and _PROSE_LINE_RE.match(line):
            break
        if kept and blank_before and not _SQL_LINE_START_RE.match(line):
            break
        blank_before = False
        kept.append(line)
    return "\n".join(kept)


def analyse_llm_sql(text: str | None) -> SQLExtraction:
    raw = _THINK_RE.sub("", text or "").strip()
    if NO_SQL in raw and not re.search(r"\bSELECT\b", raw, re.IGNORECASE):
        return SQLExtraction(None, False, False)
    candidate, unclosed = raw, False
    for match in _FENCE_RE.finditer(raw):
        body = match.group(3)
        lang = match.group(2).lower()
        if lang in ("", "sql", "postgres", "postgresql", "pgsql", "psql") and re.search(
            r"\b(SELECT|WITH)\b", body, re.IGNORECASE
        ):
            candidate = body
            unclosed = raw.find(match.group(1), match.start(3)) == -1
            break
    start = _SQL_START_LINE_RE.search(candidate) or _SQL_START_ANY_RE.search(candidate)
    if start:
        candidate = candidate[start.start(1) :]
    sql = _cut_trailing_prose(candidate).strip().rstrip(";").strip()
    if sql.startswith(("```", "~~~")):
        sql = sql.strip("`~").removeprefix("sql").strip()
    if not sql:
        return SQLExtraction(None if NO_SQL in raw else "", unclosed, True)
    return SQLExtraction(sql, unclosed, sql != raw.strip().rstrip(";").strip())


def extract_sql(text: str) -> str | None:
    """Extrait la requête de la réponse du LLM ; None si le LLM dit qu'aucune requête n'est utile."""
    return analyse_llm_sql(text).sql or None


# --------------------------------------------------------------------------- #
# Fonctions pures
# --------------------------------------------------------------------------- #
def to_jsonable(value: Any) -> Any:
    """Valeurs PostgreSQL -> JSON (Decimal, dates)."""
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "<binaire>"
    return value


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, decimal.Decimal)) and not isinstance(value, bool)


def format_number(value: Any, column: str = "") -> str:
    """Nombre lisible à la française : 265,0073 -> « 265 » ; 0,05083 -> « 0,0508 » ; 18.24 (pct) -> « 18,2 % »."""
    number = float(value)
    if column.lower().endswith(("_pct", "pourcentage", "percent")):
        text = f"{number:,.1f} %"
    elif isinstance(value, int):
        text = f"{value:,d}"
    elif abs(number) >= 100:
        text = f"{number:,.0f}"
    elif abs(number) >= 1:
        text = f"{number:,.1f}"
    elif number == 0:
        text = "0"
    else:
        text = f"{number:.3g}"
    return text.replace(",", " ").replace(".", ",")


def format_rows(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    return [{c: (format_number(v, c) if _is_number(v) else v) for c, v in zip(columns, r)} for r in rows]


_TIME_COLUMN_RE = re.compile(
    r"date|week|semaine|month|mois|year|annee|année|jour|day|quarter|trimestre|periode", re.IGNORECASE
)


def _ratio(a: float, b: float) -> str:
    return format_number(a / b) if b else "n/a"


def compute_facts(columns: Sequence[str], rows: Sequence[Sequence[Any]], limit: int | None = None) -> list[str]:
    """Faits calculés en Python (le LLM ne fait pas de calcul) : écart 1er/2e, cumul des parts, évolution."""
    if len(rows) < 2 or len(columns) < 2:
        return []
    numeric = [
        i
        for i, c in enumerate(columns)
        if all(_is_number(r[i]) or r[i] is None for r in rows) and any(_is_number(r[i]) for r in rows)
    ]
    labels = [i for i in range(len(columns)) if i not in numeric]
    measures = [i for i in numeric if not columns[i].lower().endswith("_pct")]
    pcts = [i for i in numeric if columns[i].lower().endswith("_pct")]
    if not measures:
        return []
    m = measures[0]
    facts: list[str] = []
    time_axis = next((i for i in range(len(columns)) if _TIME_COLUMN_RE.search(columns[i])), None)
    if time_axis is not None and time_axis != m and all(_is_number(r[m]) for r in rows):
        first, last = rows[0], rows[-1]
        a, b = float(first[m]), float(last[m])
        if a:
            change = (b - a) / abs(a) * 100
            facts.append(
                f"{columns[m]} passe de {format_number(a)} ({first[time_axis]}) à {format_number(b)} "
                f"({last[time_axis]}) : {'+' if change >= 0 else ''}{format_number(change)} %."
            )
        peak = max(rows, key=lambda r: float(r[m]))
        facts.append(f"Maximum de {columns[m]} : {format_number(peak[m])} ({peak[time_axis]}).")
        return facts
    if not labels:
        return []
    lab = labels[0]
    one, two = rows[0], rows[1]
    if _is_number(one[m]) and _is_number(two[m]) and float(two[m]) > 0 and float(one[m]) >= float(two[m]):
        # seulement si le résultat est trié du plus grand au plus petit (sinon « devance de 0 % » n'a aucun sens)
        a, b = float(one[m]), float(two[m])
        if a / b >= 1.5:
            gap = f"le 1er fait {_ratio(a, b)} fois le 2e"
        elif (a / b - 1) * 100 < 0.5:
            gap = "les deux premiers sont quasiment à égalité (écart inférieur à 0,5 %)"
        else:
            gap = f"le 1er devance le 2e de {format_number((a / b - 1) * 100)} %"
        facts.append(f"1er : {one[lab]} ({format_number(a)}) ; 2e : {two[lab]} ({format_number(b)}) ; {gap}.")
    if pcts:
        p = pcts[0]
        top = [float(r[p]) for r in rows[:3] if _is_number(r[p])]
        if len(top) == 3:
            facts.append(f"Les 3 premiers cumulent {format_number(sum(top), 'x_pct')} du total.")
        shown = sum(float(r[p]) for r in rows if _is_number(r[p]))
        if shown < 99.5:
            facts.append(f"Les {len(rows)} lignes affichées représentent {format_number(shown, 'x_pct')} du total.")
    if limit and len(rows) >= limit:
        facts.append(f"Résultat limité aux {limit} premières lignes.")
    return facts


def _labelled(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    """Lignes avec les libellés métier (« Couleur », « Articles vendus ») : le LLM ne voit aucun nom de colonne."""
    labels = [column_label(c) for c in columns]
    return [
        {lab: (format_number(v, c) if _is_number(v) else v) for lab, c, v in zip(labels, columns, r)} for r in rows
    ]


def format_extracts(contexts: Sequence[str]) -> str:
    return "\n\n".join(f"[{i}] {c}" for i, c in enumerate(contexts, start=1)) or "(aucun extrait)"


def build_sql_messages(
    question: str,
    contexts: Sequence[str],
    previous: str | None = None,
    error: str | None = None,
    *,
    hint: str | None = None,
    calendar: DataCalendar | None = None,
    context: str | None = None,
) -> list[dict]:
    hint_text = f"\n{hint}" if hint else ""
    context_text = f"{context}\n\n" if context else ""
    user = (
        f"Extraits du corpus (définitions de KPI) :\n\n{format_extracts(contexts)}\n\n{context_text}"
        f"Question : {question}{hint_text}"
    )
    messages = [{"role": "system", "content": sql_system_prompt(calendar)}, {"role": "user", "content": user}]
    if previous is not None:
        messages.append({"role": "assistant", "content": f"```sql\n{previous}\n```"})
        messages.append({"role": "user", "content": correction_message(error or "")})
    return messages


def correction_message(error: str) -> str:
    """Consigne de correction ciblée selon l'erreur."""
    advice = "Corrige-la en respectant les consignes."
    unknown = re.search(r"Colonne inconnue : (\w+)", error) or re.search(r'column "?([\w.]+)"? does not exist', error)
    if unknown:
        name = unknown.group(1).split(".")[-1].lower()
        close = difflib.get_close_matches(name, sorted(COLUMN_NAMES), n=3, cutoff=0.5)
        if close:
            advice = f"Colonnes existantes proches : {', '.join(close)}. " + advice
    elif "illisible" in error or "coupée" in error:
        advice = (
            "Réponds UNIQUEMENT par la requête complète dans un bloc ```sql ... ``` fermé, sans aucun texte "
            "autour ni commentaire, et la plus courte possible."
        )
    elif "CURRENT_DATE" in error or "now()" in error:
        advice = "Utilise le filtre date_key BETWEEN de la période demandée. " + advice
    return f"Cette requête a été refusée : {error}\n{advice}"


def build_answer_messages(
    question: str,
    sql: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    total_rows: int,
    *,
    period: str | None = None,
    facts: Sequence[str] = (),
    calendar: DataCalendar | None = None,
    plan: AnalysisPlan | None = None,
    truncated: bool = False,
) -> list[dict]:
    """Messages de rédaction. Le LLM reçoit les libellés métier, jamais la requête ni les noms de colonnes."""
    cal = calendar or DataCalendar.default()
    if plan is not None:
        shown, note = preview_rows(plan, columns, rows, MAX_ROWS_TO_LLM)
        what = f"Analyse réalisée : {plan.describe(cal)}\n\n"
    else:
        shown = list(rows[:MAX_ROWS_TO_LLM])
        note = (
            f"les {MAX_ROWS_TO_LLM} premières sur {total_rows}"
            if total_rows > MAX_ROWS_TO_LLM
            else f"{total_rows} ligne(s), toutes affichées"
        )
        what = ""
    if truncated:
        note += " ; ATTENTION : résultat tronqué par la limite de lignes"
    scope = period or f"toute la période des données (du {cal.first:%d/%m/%Y} au {cal.last:%d/%m/%Y})"
    facts_text = "\n".join(f"- {humanize(f)}" for f in facts) or "- (aucun)"
    user = (
        f"Question : {question}\n\n{what}Période analysée : {scope}\n\n"
        f"Faits calculés (exacts, sur toutes les lignes, à utiliser en priorité) :\n{facts_text}\n\n"
        f"Aperçu du résultat ({note}) :\n{json.dumps(_labelled(columns, shown), ensure_ascii=False, default=str)}"
    )
    return [{"role": "system", "content": ANSWER_SYSTEM_PROMPT}, {"role": "user", "content": user}]


def _sign_pct(a: float, b: float) -> str:
    if not a:
        return "n/a"
    pct = (b - a) / abs(a) * 100
    word = "hausse" if pct > 0 else ("recul" if pct < 0 else "stable")
    return f"{'+' if pct >= 0 else '-'}{format_number(abs(pct))} % ({word})"


def _num(value: Any) -> float:
    return float(value) if _is_number(value) else 0.0


def compute_comparison_facts(
    columns: Sequence[str], rows: Sequence[Sequence[Any]], comparison: tuple[Period, Period] | None = None
) -> list[str]:
    """Variations entre deux périodes, calculées en Python (le LLM ne calcule rien).

    Format long : une ligne par période (P1, P2) -> variation de chaque mesure, et par jour si les durées diffèrent.
    Format large : une ligne par segment avec <mesure>_p1 / <mesure>_p2 -> variation totale et contribution des
    segments à l'écart (« Menswear explique 45 % de la baisse »).
    """
    if not rows:
        return []
    cols = [c.lower() for c in columns]
    label_idx = next((i for i in range(len(cols)) if not all(_is_number(r[i]) for r in rows)), None)
    days = (comparison[0].days, comparison[1].days) if comparison else None
    names = (f"P1 {comparison[0].short}", f"P2 {comparison[1].short}") if comparison else ("P1", "P2")
    facts: list[str] = []
    pairs = [
        (c[:-3], i, cols.index(c[:-3] + "_p2"))
        for i, c in enumerate(cols)
        if c.endswith("_p1") and c[:-3] + "_p2" in cols
    ]
    if pairs:
        for name, i, j in pairs[:2]:
            a, b = sum(_num(r[i]) for r in rows), sum(_num(r[j]) for r in rows)
            facts.append(
                f"{name} total ({len(rows)} segments affichés) : {format_number(a)} ({names[0]}) -> "
                f"{format_number(b)} ({names[1]}) : {_sign_pct(a, b)}."
            )
            if days and days[0] != days[1]:
                facts.append(
                    f"{name} par jour : {format_number(a / days[0])} -> {format_number(b / days[1])} : "
                    f"{_sign_pct(a / days[0], b / days[1])}."
                )
            total = b - a
            if label_idx is not None and total:
                ranked = sorted(rows, key=lambda r: abs(_num(r[j]) - _num(r[i])), reverse=True)
                for r in ranked[:3]:
                    diff = _num(r[j]) - _num(r[i])
                    share = diff / total * 100
                    facts.append(
                        f"{r[label_idx]} : {name} {format_number(_num(r[i]))} -> {format_number(_num(r[j]))} "
                        f"({_sign_pct(_num(r[i]), _num(r[j]))}), soit {format_number(share)} % de l'écart "
                        f"total de {name}."
                    )
        return facts
    if len(rows) != 2:
        return []
    first, second = rows
    if label_idx is not None and str(first[label_idx]).strip().upper().startswith("P2"):
        first, second = second, first
    labels = (str(first[label_idx]), str(second[label_idx])) if label_idx is not None else names
    nbj = cols.index("nb_jours") if "nb_jours" in cols else None
    if nbj is not None and _is_number(first[nbj]) and _is_number(second[nbj]):
        days = (int(first[nbj]), int(second[nbj]))
    measures = [
        i
        for i, c in enumerate(cols)
        if i != label_idx
        and i != nbj
        and not c.endswith("_pct")
        and _is_number(first[i])
        and _is_number(second[i])
        and not _TIME_COLUMN_RE.fullmatch(c)
    ]
    for i in measures:
        a, b = _num(first[i]), _num(second[i])
        facts.append(
            f"{columns[i]} : {format_number(a)} ({labels[0]}) -> {format_number(b)} ({labels[1]}) : {_sign_pct(a, b)}."
        )
        if days and days[0] != days[1] and days[0] and days[1]:
            facts.append(
                f"{columns[i]} par jour : {format_number(a / days[0])} -> {format_number(b / days[1])} : "
                f"{_sign_pct(a / days[0], b / days[1])}."
            )
    if facts and days and days[0] != days[1]:
        facts.append(
            f"Les deux périodes n'ont pas la même durée ({days[0]} jours contre {days[1]}) : la "
            "variation par jour est la comparaison juste."
        )
    return facts


def build_analysis_messages(
    question: str,
    previous: Turn,
    sql: str | None,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    facts: Sequence[str],
    scope: str,
) -> list[dict]:
    prev_rows = json.dumps(_labelled(previous.columns, previous.rows[:15]), ensure_ascii=False, default=str)
    prev_facts = "\n".join(f"- {humanize(f)}" for f in previous.facts) or "- (aucun)"
    new_facts = "\n".join(f"- {humanize(f)}" for f in facts) or "- (aucun)"
    drill = (
        "Approfondissement exécuté sur la base (décomposition par segment). Résultat :\n"
        f"{json.dumps(_labelled(columns, rows[:15]), ensure_ascii=False, default=str)}"
        if sql
        else "(pas de requête d'approfondissement : analyse le résultat précédent seulement)"
    )
    user = (
        f"Demande : {question}\n\nPériode(s) : {scope}\n\nQuestion précédente : {previous.question}\n"
        f"Résultat précédent :\n{prev_rows}\nFaits calculés du résultat précédent :\n{prev_facts}\n\n"
        f"Faits calculés de l'approfondissement (exacts, à utiliser en priorité) :\n{new_facts}\n\n{drill}"
    )
    return [{"role": "system", "content": ANALYSIS_SYSTEM_PROMPT}, {"role": "user", "content": user}]


def followup_context(kind: str, previous: Turn, question: str, comparison: tuple[Period, Period] | None) -> str:
    head = (
        f"Conversation : question précédente : « {previous.question} »\nRequête précédente :\n```sql\n"
        f"{previous.sql}\n```"
    )
    if kind == "suite":
        return (
            f"{head}\nLa nouvelle question est une SUITE : reprends la requête précédente en appliquant "
            f"seulement le changement demandé (« {question} »)."
        )
    shown = json.dumps(format_rows(previous.columns, previous.rows[:10]), ensure_ascii=False, default=str)
    target = (
        "Utilise les colonnes <mesure>_p1 et <mesure>_p2 (count(*) FILTER (WHERE f.date_key BETWEEN ...)) pour les "
        "deux périodes de la comparaison ci-dessous, ORDER BY l'écart absolu décroissant, LIMIT 10."
        if comparison
        else "Donne la part du total en % par segment, LIMIT 10."
    )
    return (
        f"{head}\nRésultat précédent (extrait) : {shown}\n"
        "Tâche : écris UNE requête d'APPROFONDISSEMENT qui explique ce résultat : mêmes mesures, mêmes filtres, "
        "décomposées par un segment pertinent (product_group_name par défaut ; index_group_name pour la clientèle ; "
        "product_type_name si le résultat précédent était déjà par groupe ; colour_group_name pour les couleurs). "
        f"{target}"
    )


def fallback_answer(facts: Sequence[str], scope: str) -> str:
    """Réponse rédigée sans LLM, à partir des faits calculés (jamais d'écran vide sous un graphique)."""
    if not facts:
        body = "Le résultat est affiché dans le tableau et le graphique ci-dessous."
    else:
        body = f"**{facts[0]}**" + "".join(f"\n• {f}" for f in facts[1:6])
    return humanize(
        f"{body}\n\nPérimètre : {scope} ; montants en indice de prix (pas des euros).\n"
        "(Texte rédigé automatiquement à partir des chiffres calculés : le modèle de langue n'a renvoyé "
        "aucun texte.)"
    )


def no_previous_answer() -> str:
    return (
        "Je n'ai pas de résultat précédent à analyser dans cette conversation (l'API a peut-être redémarré). "
        "Pose d'abord une question chiffrée, par exemple « Compare les ventes d'août 2020 et de septembre 2020 », "
        "puis demande « Analyse ces résultats »."
    )


def build_doc_messages(question: str, contexts: Sequence[str]) -> list[dict]:
    return [
        {"role": "system", "content": DOC_SYSTEM_PROMPT},
        {"role": "user", "content": f"Extraits du corpus :\n\n{format_extracts(contexts)}\n\nQuestion : {question}"},
    ]


def out_of_range_answer(period: Period, calendar: DataCalendar) -> str:
    return (
        f"Il n'y a aucune vente pour {period.label} : les données couvrent du {calendar.first:%d/%m/%Y} au "
        f"{calendar.last:%d/%m/%Y}. Essaie par exemple « ce mois-ci » (= le dernier mois disponible, "
        f"{calendar.last:%m/%Y})."
    )


async def collect(llm: LLM, messages: list[dict]) -> str:
    return "".join([part async for part in llm.stream(messages)])


def with_max_tokens(llm: Any, max_tokens: int) -> Any:
    """Copie du client LLM avec plus de jetons pour écrire le SQL (le client partagé n'est pas modifié).

    Gère le client S3 (attribut max_tokens) et l'enveloppe TrackedLLM de la S5 (attribut inner).
    Les faux LLM des tests n'ont ni l'un ni l'autre : ils sont rendus tels quels.
    """
    current = getattr(llm, "max_tokens", None)
    if isinstance(current, int):
        if current >= max_tokens:
            return llm
        clone = copy.copy(llm)
        clone.max_tokens = max_tokens
        return clone
    inner = getattr(llm, "inner", None)
    if inner is not None and isinstance(getattr(inner, "max_tokens", None), int):
        wrapper = copy.copy(llm)  # même liste de chronométrage (calls)
        wrapper.inner = with_max_tokens(inner, max_tokens)
        return wrapper
    return llm


# --------------------------------------------------------------------------- #
# Exécution réelle (rôle en lecture seule)
# --------------------------------------------------------------------------- #
class ReaderExecutor:
    """Exécute le SQL validé avec le rôle retailbi_reader (SQLAlchemy 2.0 async + asyncpg)."""

    def __init__(self, max_rows: int = DEFAULT_MAX_ROWS) -> None:
        self.max_rows = max_rows

    async def run(self, sql: str) -> tuple[list[str], list[list[Any]]]:
        from sqlalchemy import text

        from app.db.database import get_reader_sessionmaker

        async with get_reader_sessionmaker()() as session, session.begin():
            await session.execute(text("SET TRANSACTION READ ONLY"))
            result = await session.execute(text(sql))
            columns = list(result.keys())
            # la requête porte toujours un LIMIT validé : on lit jusqu'à SERIES_MAX_ROWS (série par jour x segments)
            rows = [[to_jsonable(v) for v in row] for row in result.fetchmany(max(self.max_rows, SERIES_MAX_ROWS))]
        return columns, rows


_CALENDAR_CACHE: dict[str, DataCalendar] = {}
CALENDAR_SQL = "SELECT min(date_key) AS first_key, max(date_key) AS last_key FROM fact_sales"


async def load_calendar(executor: Any) -> DataCalendar:
    """Dernière date de vente lue dans la base (une fois par processus) ; valeurs par défaut si impossible.

    Seul le vrai ReaderExecutor interroge la base : les exécuteurs simulés des tests gardent le calendrier
    par défaut (leurs assertions « exécuté une seule fois » restent vraies).
    """
    if "db" in _CALENDAR_CACHE:
        return _CALENDAR_CACHE["db"]
    if not isinstance(executor, ReaderExecutor):
        return DataCalendar.default()
    try:
        _, rows = await asyncio.wait_for(executor.run(CALENDAR_SQL), timeout=5)
        calendar = DataCalendar.from_date_keys(rows[0][0], rows[0][1])
        logger.info("Calendrier des données : %s -> %s", calendar.first, calendar.last)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Calendrier non lu dans la base (%s) : valeurs par défaut", type(exc).__name__)
        calendar = DataCalendar.default()
    _CALENDAR_CACHE["db"] = calendar
    return calendar


async def load_catalog(executor: Any) -> None:
    """Valeurs réelles des axes (couleurs, types de produits...) pour reconnaître « Black », « Trousers »...

    Lue une fois par processus avec le vrai ReaderExecutor ; les tests gardent la liste par défaut.
    """
    if "catalog" in _CALENDAR_CACHE or not isinstance(executor, ReaderExecutor):
        return
    try:
        _, rows = await asyncio.wait_for(executor.run(CATALOG_SQL), timeout=10)
        set_value_catalog(rows)
        logger.info("Catalogue des valeurs chargé : %s valeurs", len(rows))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Catalogue des valeurs non lu (%s) : liste par défaut", type(exc).__name__)
    _CALENDAR_CACHE["catalog"] = DataCalendar.default()


# --------------------------------------------------------------------------- #
# Service
# --------------------------------------------------------------------------- #
class CopilotService:
    def __init__(
        self,
        retrieve: RetrieveFn,
        llm: LLM,
        executor: SQLExecutor,
        *,
        max_rows: int = DEFAULT_MAX_ROWS,
        calendar: DataCalendar | None = None,
        planner: bool = True,
    ) -> None:
        self.retrieve, self.llm, self.executor, self.max_rows = retrieve, llm, executor, max_rows
        self.calendar = calendar
        self.planner = planner  # False : SQL toujours écrit par le LLM (tests du chemin LLM, comparaison avant/après)

    async def stream(self, question: str, mode: str = "auto", session_id: str | None = None) -> AsyncIterator[dict]:
        started = time.perf_counter()
        timings: dict[str, float] = {}

        def lap(name: str, t0: float) -> None:
            timings[name] = round((time.perf_counter() - t0) * 1000, 1)

        def finish_now(answer: str, extra: dict[str, Any] | None = None) -> list[dict]:
            timings["ttft_ms"] = timings["total_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return [
                {"type": "token", "text": answer},
                {"type": "done", "answer": answer, "kind": "doc", "sql": None, "timings": timings, **(extra or {})},
            ]

        # 0. Question de suivi ? (mémoire de la session, sans LLM)
        previous = STORE.get(session_id)
        followup: str | None = None
        if mode != "doc" and previous is not None:
            if is_analysis_request(question):
                followup = "analyse"
            elif is_elliptic_followup(question):
                followup = "suite"

        # 1. Contexte RAG (définitions de KPI, règles métier)
        t0 = time.perf_counter()
        search = f"{previous.question} {question}" if followup and previous else question
        try:
            retrieval = await self.retrieve(search)
        except Exception as exc:  # noqa: BLE001
            yield {"type": "error", "stage": "retrieval", "message": f"Recherche documentaire impossible : {exc}"}
            return
        lap("retrieval_ms", t0)
        contexts = list(retrieval.get("contexts", []))
        yield {
            "type": "retrieval",
            "chunks": retrieval.get("chunks", []),
            "contexts": contexts,
            "timings": retrieval.get("timings", {}),
        }
        if mode != "doc" and followup is None and refers_to_previous(question):
            for event in finish_now(no_previous_answer()):
                yield event
            return

        # 2. Compréhension de la question : période(s), comparaison, « top N » (sans LLM)
        calendar = self.calendar or await load_calendar(self.executor)
        comparison = resolve_comparison(question, calendar) if mode != "doc" else None
        period = resolve_period(question, calendar) if mode != "doc" and comparison is None else None
        if period is not None and "stock" in question.lower() and not period.outside:
            period = None  # le stock a son propre calendrier hebdomadaire : max(date_key) de fact_stock
        if previous is not None and followup == "suite" and comparison is None and period is None:
            comparison, period = previous.comparison, previous.period
        if previous is not None and followup == "analyse":
            comparison, period = previous.comparison, previous.period
            if comparison is None and period is not None:
                before = previous_period(period, calendar)
                comparison = (before, period) if before is not None else None
        top_n = requested_top_n(question) if followup is None else None
        if period is not None and period.outside:
            if mode == "sql":
                yield {"type": "error", "stage": "sql", "message": out_of_range_answer(period, calendar)}
                return
            for event in finish_now(out_of_range_answer(period, calendar), {"period": period.label}):
                yield event
            return
        if comparison is not None:
            scope = f"comparaison P1 = {comparison[0].label} / P2 = {comparison[1].label}"
            hint: str | None = comparison_hint(*comparison)
        elif period is not None:
            scope, hint = period.label, period.sql_hint()
        else:
            scope = f"toute la période des données (du {calendar.first:%d/%m/%Y} au {calendar.last:%d/%m/%Y})"
            hint = None
        context = followup_context(followup, previous, question, comparison) if followup and previous else None

        # 2 bis. Plan d'analyse : mesure x axe x granularité x période, SQL écrit par le code (sans LLM)
        plan: AnalysisPlan | None = None
        if mode != "doc" and self.planner:
            await load_catalog(self.executor)
            prev_plan = previous.plan if previous is not None else None
            if followup == "analyse":
                plan = drill_plan(prev_plan, calendar) if prev_plan is not None else None
            else:
                plan = plan_question(question, calendar, prev_plan)
        if plan is not None:
            if plan.comparison is not None:
                comparison, period = plan.comparison, None
                scope = f"{plan.comparison[0].label} comparé à {plan.comparison[1].label}"
            else:
                comparison, period = None, plan.period
                scope = scope_text(plan.period, calendar)

        # 3. Génération + validation du SQL (deux corrections autorisées)
        validated: ValidatedSQL | None = None
        columns: list[str] = []
        rows: list[list[Any]] = []
        limit_reason: str | None = None
        engine = "llm"
        if plan is not None:
            t0 = time.perf_counter()
            try:
                validated = validate_sql(*render_sql(plan, calendar))
                t1 = time.perf_counter()
                columns, rows = await self.executor.run(validated.sql)
                lap("sql_exec_ms", t1)
                lap("sql_total_ms", t0)
                engine = "planner"
            except Exception as exc:  # noqa: BLE001
                root = getattr(exc, "orig", None) or exc.__cause__ or exc
                if isinstance(exc, (OSError, asyncio.TimeoutError)) or isinstance(root, OSError):
                    yield {
                        "type": "error",
                        "stage": "database",
                        "message": f"Base PostgreSQL injoignable : {type(root).__name__}",
                    }
                    return
                # requête du plan refusée ou en erreur (ne devrait pas arriver) : le LLM prend le relais
                logger.error("Plan d'analyse abandonné (%s) : %s", type(exc).__name__, str(exc)[:300])
                plan, validated, columns, rows = None, None, [], []
        if mode != "doc" and plan is None:
            sql_llm = with_max_tokens(self.llm, SQL_MAX_TOKENS)
            messages = build_sql_messages(question, contexts, hint=hint, calendar=calendar, context=context)
            failed = False
            nudged = False
            error = ""
            t0 = time.perf_counter()
            attempt = 0
            while attempt < MAX_ATTEMPTS:
                attempt += 1
                try:
                    raw = await collect(sql_llm, messages)
                except Exception as exc:  # noqa: BLE001
                    yield {"type": "error", "stage": "llm", "message": f"LLM indisponible : {exc}"}
                    return
                extraction = analyse_llm_sql(raw)
                if extraction.sql is None:
                    data_question = bool(_QUANT_RE.search(question)) or followup is not None
                    if (period or comparison or followup) and data_question and not nudged:
                        # « ce mois-ci », « analyse ces résultats » : le LLM croit parfois qu'il n'y a rien à calculer
                        nudged = True
                        attempt -= 1
                        messages += [
                            {"role": "assistant", "content": NO_SQL},
                            {
                                "role": "user",
                                "content": f"La base contient bien des ventes pour cette demande ({scope}). Si "
                                "l'indicateur est calculable avec le schéma, écris la requête avec les filtres "
                                f"donnés ; sinon réponds encore {NO_SQL}.",
                            },
                        ]
                        continue
                    failed = False
                    break
                sql = extraction.sql
                try:
                    validated = validate_sql(sql, self.max_rows)
                    if top_n is not None and comparison is None and validated.limit > top_n:
                        validated = validate_sql(validated.sql, top_n)
                        limit_reason = f"LIMIT ramené à {top_n} (la question demande un top {top_n})"
                except SQLValidationError as exc:
                    error = str(exc)
                    if extraction.unclosed_fence and "illisible" in error:
                        error += " (réponse coupée : bloc ```sql jamais fermé)"
                    yield {
                        "type": "sql_rejected",
                        "attempt": attempt,
                        "sql": sql,
                        "reason": error,
                        "raw_excerpt": (raw or "")[:300],
                    }
                    messages = messages[:2] + [
                        {"role": "assistant", "content": f"```sql\n{sql}\n```"},
                        {"role": "user", "content": correction_message(error)},
                    ]
                    validated, failed = None, True
                    continue
                # 4. Exécution en lecture seule
                t1 = time.perf_counter()
                try:
                    columns, rows = await self.executor.run(validated.sql)
                except Exception as exc:  # noqa: BLE001
                    root = getattr(exc, "orig", None) or exc.__cause__ or exc
                    if isinstance(exc, (OSError, asyncio.TimeoutError)) or isinstance(root, OSError):
                        yield {
                            "type": "error",
                            "stage": "database",
                            "message": f"Base PostgreSQL injoignable : {type(root).__name__}",
                        }
                        return
                    reason = (str(root).splitlines() or [""])[0][:300]
                    error = f"Erreur PostgreSQL : {reason}"
                    yield {"type": "sql_rejected", "attempt": attempt, "sql": validated.sql, "reason": error}
                    messages = messages[:2] + [
                        {"role": "assistant", "content": f"```sql\n{validated.sql}\n```"},
                        {"role": "user", "content": correction_message(error)},
                    ]
                    validated, failed = None, True
                    continue
                lap("sql_exec_ms", t1)
                failed = False
                break
            lap("sql_total_ms", t0)
            if validated is None and failed and followup != "analyse":
                yield {"type": "error", "stage": "sql", "message": f"Impossible d'écrire une requête valide : {error}"}
                return
            if mode == "sql" and validated is None and followup != "analyse":
                yield {
                    "type": "error",
                    "stage": "sql",
                    "message": "Cette question ne demande pas de chiffre tiré des données.",
                }
                return

        facts: list[str] = []
        truncated = False
        if validated is not None:
            # un « top N » qui renvoie N lignes n'est pas tronqué ; une série (top_n = nb de segments) peut l'être
            wanted = (plan.top_n if plan.kind in ("ranking", "growth", "comparison") else None) if plan else top_n
            truncated = validated.limit > 1 and len(rows) >= validated.limit and wanted is None
            yield {
                "type": "sql",
                "sql": validated.sql,
                "tables": validated.tables,
                "limit": validated.limit,
                "limit_added": validated.limit_added,
                "limit_reason": limit_reason,
                "period": scope if (period or comparison or plan) else None,
                "followup": followup,
                "analysis": plan.describe(calendar) if plan is not None else None,
            }
            yield {
                "type": "rows",
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "synthetic": "fact_stock" in validated.tables,
                "labels": column_labels(columns),
                "truncated": truncated,
            }
            if plan is not None:
                facts = compute_plan_facts(plan, columns, rows, calendar, validated.limit)
            else:
                facts = compute_comparison_facts(columns, rows, comparison) if comparison else []
                facts = facts or compute_facts(columns, rows, validated.limit if top_n else None)
                if truncated:
                    facts.append(f"Attention : résultat tronqué à {validated.limit} lignes (limite de sécurité).")
        if followup == "analyse" and previous is not None:
            if validated is None:  # approfondissement impossible : on analyse le résultat précédent (preuve = son SQL)
                yield {
                    "type": "sql",
                    "sql": previous.sql,
                    "tables": [],
                    "limit": len(previous.rows),
                    "limit_added": False,
                    "limit_reason": None,
                    "period": scope,
                    "followup": followup,
                }
                yield {
                    "type": "rows",
                    "columns": previous.columns,
                    "rows": previous.rows,
                    "row_count": len(previous.rows),
                    "synthetic": False,
                    "labels": column_labels(previous.columns),
                    "truncated": False,
                }
            messages = build_analysis_messages(
                question, previous, validated.sql if validated else None, columns, rows, facts, scope
            )
        elif validated is not None:
            messages = build_answer_messages(
                question,
                validated.sql,
                columns,
                rows,
                len(rows),
                period=scope if (period or comparison or plan) else None,
                facts=facts,
                calendar=calendar,
                plan=plan,
                truncated=truncated,
            )
        else:
            messages = build_doc_messages(question, contexts)

        # 5. Réponse en streaming
        t0 = time.perf_counter()
        parts: list[str] = []
        answer_llm = with_max_tokens(self.llm, ANSWER_MAX_TOKENS) if validated or followup == "analyse" else self.llm
        natural = NaturalStream()  # langage naturel : « CA », « units », « fact_sales », « &#39; » réécrits au vol
        try:
            async for token in answer_llm.stream(messages):
                piece = natural.feed(token)
                if piece:
                    if not parts:
                        timings["ttft_ms"] = round((time.perf_counter() - started) * 1000, 1)
                    parts.append(piece)
                    yield {"type": "token", "text": piece}
        except Exception as exc:  # noqa: BLE001
            yield {"type": "error", "stage": "llm", "message": f"LLM indisponible : {exc}"}
            return
        tail = natural.flush()
        if tail:
            if not parts:
                timings["ttft_ms"] = round((time.perf_counter() - started) * 1000, 1)
            parts.append(tail)
            yield {"type": "token", "text": tail}
        answer = "".join(parts).strip()
        if not answer and (validated is not None or followup == "analyse"):
            # le LLM n'a rien écrit (jetons épuisés, filtre...) : rédaction de secours à partir des faits calculés
            answer = fallback_answer(facts or (previous.facts if previous else []), scope)
            timings["ttft_ms"] = round((time.perf_counter() - started) * 1000, 1)
            timings["answer_fallback"] = 1.0
            yield {"type": "token", "text": answer}
        lap("answer_ms", t0)
        timings["total_ms"] = round((time.perf_counter() - started) * 1000, 1)
        evidence_sql = validated.sql if validated else (previous.sql if followup == "analyse" and previous else None)
        if validated is not None:
            STORE.put(
                session_id,
                Turn(
                    question,
                    validated.sql,
                    list(columns),
                    [list(r) for r in rows],
                    answer,
                    period,
                    comparison,
                    list(facts),
                    plan=plan,
                ),
            )
        yield {
            "type": "done",
            "answer": answer,
            "kind": "sql" if evidence_sql else "doc",
            "sql": evidence_sql,
            "timings": timings,
            "period": scope if (period or comparison or plan) else None,
            "followup": followup,
            "engine": engine if validated is not None else ("llm" if evidence_sql else "doc"),
        }


def make_rag_retrieve(engine: Any) -> RetrieveFn:
    """Adapte le RAGEngine de la S3 (synchrone, lourd) en fonction asynchrone non bloquante."""

    async def retrieve(question: str) -> dict:
        result = await asyncio.to_thread(engine.retrieve, question)
        return {
            "chunks": [
                {
                    "chunk_id": c.chunk_id,
                    "doc_id": c.doc_id,
                    "section": c.section,
                    "parent_id": getattr(c, "parent_id", None),
                    "content": c.content,
                    "scores": {k: round(v, 4) for k, v in c.scores.items()},
                }
                for c in result.reranked
            ],
            "contexts": engine.build_contexts(result.reranked),
            "timings": {k: round(v, 1) for k, v in result.timings.items()},
        }

    return retrieve
