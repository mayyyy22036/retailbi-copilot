"""Compare le dictionnaire de données aux vrais en-têtes des CSV H&M.

Le dictionnaire (data/raw/corpus/dictionnaire_donnees.md) est écrit d'après la description
publique du jeu. Ce script vérifie qu'il correspond aux fichiers que tu as réellement téléchargés,
pour que le futur Text-to-SQL ne reçoive pas de noms de colonnes inventés.

Usage :
    python scripts/check_dictionary.py --raw-dir data/raw
    python scripts/check_dictionary.py --raw-dir data/raw/sample
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# section du dictionnaire -> fichier CSV correspondant
TABLES = {
    "Table transactions_train": "transactions_train.csv",
    "Table articles": "articles.csv",
    "Table customers": "customers.csv",
}


def documented_columns(markdown: str) -> dict[str, list[str]]:
    """Extrait, pour chaque table, les noms de colonnes de la première colonne du tableau."""
    result: dict[str, list[str]] = {}
    section = None
    for line in markdown.splitlines():
        heading = re.match(r"^##\s+(.+?)\s*$", line)
        if heading:
            section = heading.group(1)
            continue
        if section in TABLES and line.startswith("|"):
            first = line.split("|")[1].strip()
            match = re.fullmatch(r"`([^`]+)`", first)
            if match:
                result.setdefault(section, []).append(match.group(1))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--raw-dir", type=Path, default=ROOT / "data" / "raw")
    parser.add_argument("--dictionary", type=Path, default=ROOT / "data" / "raw" / "corpus" / "dictionnaire_donnees.md")
    args = parser.parse_args()

    documented = documented_columns(args.dictionary.read_text(encoding="utf-8"))
    problems = 0
    checked = 0
    for section, filename in TABLES.items():
        path = args.raw_dir / filename
        if not path.exists():
            print(f"[ignoré]  {filename} introuvable dans {args.raw_dir}")
            continue
        checked += 1
        with path.open(encoding="utf-8", newline="") as handle:
            actual = next(csv.reader(handle))
        docs = documented.get(section, [])
        missing = [c for c in actual if c not in docs]     # dans le fichier, pas dans le dictionnaire
        extra = [c for c in docs if c not in actual]       # dans le dictionnaire, pas dans le fichier
        if missing or extra:
            problems += 1
            print(f"[ÉCART]   {filename}")
            if missing:
                print(f"          colonnes du fichier absentes du dictionnaire : {missing}")
            if extra:
                print(f"          colonnes du dictionnaire absentes du fichier : {extra}")
        else:
            print(f"[OK]      {filename} : {len(actual)} colonnes conformes au dictionnaire")

    if checked == 0:
        print("Aucun CSV trouvé : télécharge les données (voir data/raw/README.md) puis relance.")
        return 2
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
