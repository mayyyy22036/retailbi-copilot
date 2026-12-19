"""Banc hors ligne : l'ancienne et la nouvelle extraction du SQL face aux sorties « sales » d'un LLM.

Chaque requête de référence du golden Text-to-SQL est habillée de 10 façons vues chez les LLM (bloc ``` non
fermé, préambule, explication après la requête, balise <think>, « SQL: », ~~~...). On compte les cas où la
requête extraite passe la validation (sql_guard) ET est identique à la référence (même SQL normalisé).

    python scripts/bench_sql_extraction.py

C'est un banc SYNTHÉTIQUE (formes de sortie écrites à la main) : il mesure la robustesse du nettoyage,
pas l'exactitude du LLM. L'exactitude réelle se mesure avec scripts/eval_text2sql.py.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.sql_guard import SQLValidationError, validate_sql  # noqa: E402
from app.services.text_to_sql import NO_SQL, extract_sql  # noqa: E402

_OLD_FENCE_RE = re.compile(r"```(?:sql)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


def old_extract_sql(text: str) -> str | None:
    """Copie de l'extraction de la séance 4 (avant le 17/12)."""
    if NO_SQL in (text or ""):
        return None
    match = _OLD_FENCE_RE.search(text or "")
    sql = (match.group(1) if match else text or "").strip()
    return sql or None


SHAPES = {
    "bloc propre": "```sql\n{sql}\n```",
    "bloc non fermé": "```sql\n{sql}",
    "bloc SQL majuscules + ;": "```SQL\n{sql};\n```",
    "préambule + bloc": "Voici la requête :\n\n```sql\n{sql}\n```",
    "bloc + explication": "```sql\n{sql}\n```\n\nCette requête répond à la question.",
    "préambule sans bloc": "Voici la requête :\n{sql};",
    "requête + explication": "{sql}\n\nCette requête calcule le résultat demandé.",
    "balise think": "<think>Je dois joindre les tables.</think>\n```sql\n{sql}\n```",
    "préfixe SQL:": "SQL: {sql}",
    "bloc ~~~": "~~~sql\n{sql}\n~~~",
}


def ok(extracted: str | None, reference: str) -> bool:
    if not extracted:
        return False
    try:
        return validate_sql(extracted).sql == validate_sql(reference).sql
    except SQLValidationError:
        return False


def main() -> int:
    items = json.loads((ROOT / "data" / "text2sql_golden.json").read_text(encoding="utf-8"))["items"]
    refs = [it["sql"] for it in items if it["sql"]]
    old_ok: Counter[str] = Counter()
    new_ok: Counter[str] = Counter()
    for shape, template in SHAPES.items():
        for ref in refs:
            raw = template.format(sql=ref)
            old_ok[shape] += ok(old_extract_sql(raw), ref)
            new_ok[shape] += ok(extract_sql(raw), ref)
    n = len(refs)
    print(f"{'Forme de sortie':28} {'Avant':>8} {'Après':>8}   ({n} requêtes du golden par forme)")
    for shape in SHAPES:
        print(f"{shape:28} {old_ok[shape]:>5}/{n} {new_ok[shape]:>5}/{n}")
    total = n * len(SHAPES)
    print(f"{'TOTAL':28} {sum(old_ok.values()):>4}/{total} {sum(new_ok.values()):>4}/{total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
