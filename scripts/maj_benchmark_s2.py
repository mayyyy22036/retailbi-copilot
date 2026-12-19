"""Met à jour data/eval/benchmark_questions.jsonl (benchmark de chunking S2) après la réécriture du
dictionnaire de données sur le schéma retail (15/12/2026) : les anciennes sections « Table articles »,
« Table transactions_train »... n'existent plus.

    python scripts/maj_benchmark_s2.py

Une copie de l'ancien fichier est gardée (.avant_retail.jsonl). Le script dit s'il reste une section
introuvable : dans ce cas, corriger la ligne à la main.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rag_core.chunking import load_corpus, split_sections  # noqa: E402

QUESTIONS = ROOT / "data" / "eval" / "benchmark_questions.jsonl"
CORPUS = ROOT / "data" / "raw" / "corpus"
DOC = "dictionnaire_donnees"
CSV_MAP = "Correspondance avec les fichiers CSV d'origine"
MAPPING = {
    "Table transactions_train": ["Table fact_sales", CSV_MAP],
    "Table articles": ["Table dim_article"],
    "Table customers": ["Table dim_customer", CSV_MAP],
    "Dimensions du modèle en étoile": ["Vue d'ensemble du modèle", "Table dim_date", "Table dim_channel"],
}


def main() -> int:
    documents, _ = load_corpus(CORPUS)
    sections = {(d.doc_id, s.title) for d in documents for s in split_sections(d.body)}
    lines = [json.loads(ln) for ln in QUESTIONS.read_text(encoding="utf-8").splitlines() if ln.strip()]

    changed = 0
    for q in lines:
        new_gold, seen = [], set()
        for g in q["gold"]:
            targets = MAPPING.get(g["section"], [g["section"]]) if g["doc_id"] == DOC else [g["section"]]
            for section in targets:
                if (g["doc_id"], section) not in seen:
                    seen.add((g["doc_id"], section))
                    new_gold.append({**g, "section": section})
        if new_gold != q["gold"]:
            print(f"{q['id']} : {[g['section'] for g in q['gold']]} -> {[g['section'] for g in new_gold]}")
            q["gold"] = new_gold
            changed += 1

    missing = [
        (q["id"], g["doc_id"], g["section"])
        for q in lines
        for g in q["gold"]
        if (g["doc_id"], g["section"]) not in sections
    ]
    if missing:
        print("\nSections toujours introuvables (à corriger à la main) :")
        for m in missing:
            print("  ", *m)
        return 1

    backup = QUESTIONS.with_suffix(".avant_retail.jsonl")
    if not backup.exists():
        shutil.copy(QUESTIONS, backup)
    QUESTIONS.write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in lines), encoding="utf-8")
    print(f"\n{changed} question(s) mise(s) à jour sur {len(lines)}. Ancienne version : {backup.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
