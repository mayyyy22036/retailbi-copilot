"""Aligne le glossaire et les règles métier sur le schéma PostgreSQL « retail » (séance 5).

Constat (capture du 16/12) : la réponse « panier moyen » citait COUNT(DISTINCT (customer_id, t_dat)), colonnes des
CSV d'origine qui n'existent pas dans la base (customer_key, date_key). Le dictionnaire avait été corrigé le 15/12,
pas le glossaire. Ce script remplace UNIQUEMENT les passages listés ci-dessous, sans toucher au reste du fichier
(fins de ligne Windows conservées), puis il faut ré-ingérer le corpus.

    python scripts/maj_corpus_s5.py            # montre ce qui va changer, n'écrit rien
    python scripts/maj_corpus_s5.py --apply    # écrit les fichiers
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "data" / "raw" / "corpus"

CHANGES: dict[str, list[tuple[str, str]]] = {
    "glossaire_kpi.md": [
        (
            "utilisé par FashionBI-Copilot. Les formules s'appuient sur la table de faits `fact_sales`",
            (
                "utilisé par RetailBI-Copilot. Les formules s'appuient sur la table de faits `fact_sales` du schéma "
                "PostgreSQL `retail`"
            ),
        ),
        ("`clients_actifs = COUNT(DISTINCT customer_id)`", "`clients_actifs = COUNT(DISTINCT customer_key)`"),
        ("`paniers = COUNT(DISTINCT (customer_id, t_dat))`", "`paniers = COUNT(DISTINCT (customer_key, date_key))`"),
    ],
    "regles_metier.md": [
        ("Règles métier et garde-fous de FashionBI-Copilot", "Règles métier et garde-fous de RetailBI-Copilot"),
        (
            "Les identifiants clients sont pseudonymisés.",
            "Les identifiants clients sont pseudonymisés : la base ne contient que `customer_key`.",
        ),
    ],
}
LEFTOVERS = ("customer_id", "t_dat", "FashionBI")


def read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="écrit les fichiers (sinon : simulation)")
    args = parser.parse_args()

    status = 0
    for name, pairs in CHANGES.items():
        path = CORPUS / name
        if not path.exists():
            print(f"[ERREUR] {path.relative_to(ROOT)} introuvable")
            status = 1
            continue
        text = read(path)
        for old, new in pairs:
            if new in text:
                print(f"[déjà fait] {name} : {new[:70]}")
            elif text.count(old) == 1:
                text = text.replace(old, new)
                print(f"[{'OK' if args.apply else 'à faire'}] {name} : {old[:45]}  ->  {new[:45]}")
            else:
                print(f"[ATTENTION] {name} : passage introuvable (fichier modifié ?) : {old[:60]}")
                status = 1
        if args.apply:
            write(path, text)
        for word in LEFTOVERS:
            for i, line in enumerate(text.splitlines(), start=1):
                if word in line:
                    print(f"    reste « {word} » dans {name}, ligne {i} : {line.strip()[:90]}")
    if not args.apply:
        print("\nSimulation : rien n'est écrit. Relancez avec --apply.")
    return status


if __name__ == "__main__":
    sys.exit(main())
