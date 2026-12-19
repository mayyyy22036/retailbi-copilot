"""Génère un échantillon cohérent du jeu H&M pour data/raw/sample/.

Principe : on tire N clients au hasard, on garde toutes leurs transactions, puis
uniquement les articles que ces transactions référencent. Les trois fichiers de
sortie restent donc cohérents entre eux (aucune clé orpheline).

Tout est lu en texte (dtype=str) pour ne jamais modifier une valeur (zéros de tête,
identifiants hachés). Les transactions sont lues par blocs : le fichier complet
(plusieurs Go) n'est jamais chargé d'un coup.

Usage :
    python scripts/make_sample.py --raw-dir data/raw --out-dir data/raw/sample --customers 1000
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

TRANSACTIONS = "transactions_train.csv"
ARTICLES = "articles.csv"
CUSTOMERS = "customers.csv"
CUSTOMER_KEY = "customer_id"
ARTICLE_KEY = "article_id"


def fail(message: str) -> None:
    print(f"Erreur : {message}", file=sys.stderr)
    sys.exit(1)


def check_columns(path: Path, needed: str) -> None:
    columns = list(pd.read_csv(path, nrows=0, dtype=str).columns)
    if needed not in columns:
        fail(f"colonne '{needed}' absente de {path.name}. Colonnes trouvées : {columns}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--out-dir", type=Path, default=Path("data/raw/sample"))
    parser.add_argument("--customers", type=int, default=1000, help="nombre de clients tirés")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--chunk-size", type=int, default=1_000_000)
    args = parser.parse_args()

    paths = {name: args.raw_dir / name for name in (TRANSACTIONS, ARTICLES, CUSTOMERS)}
    for _name, path in paths.items():
        if not path.exists():
            fail(f"fichier introuvable : {path}. Télécharge-le depuis Kaggle (voir data/raw/README.md).")

    check_columns(paths[CUSTOMERS], CUSTOMER_KEY)
    check_columns(paths[TRANSACTIONS], CUSTOMER_KEY)
    check_columns(paths[TRANSACTIONS], ARTICLE_KEY)
    check_columns(paths[ARTICLES], ARTICLE_KEY)

    args.out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Tirage des clients
    customers = pd.read_csv(paths[CUSTOMERS], dtype=str)
    n = min(args.customers, len(customers))
    sample_customers = customers.sample(n=n, random_state=args.seed)
    customer_ids = set(sample_customers[CUSTOMER_KEY])
    sample_customers.to_csv(args.out_dir / CUSTOMERS, index=False)

    # 2. Transactions de ces clients, lues par blocs
    first = True
    kept_rows = 0
    article_ids: set[str] = set()
    for chunk in pd.read_csv(paths[TRANSACTIONS], dtype=str, chunksize=args.chunk_size):
        part = chunk[chunk[CUSTOMER_KEY].isin(customer_ids)]
        if part.empty:
            continue
        part.to_csv(args.out_dir / TRANSACTIONS, index=False, mode="w" if first else "a", header=first)
        first = False
        kept_rows += len(part)
        article_ids.update(part[ARTICLE_KEY])

    if first:
        fail("aucune transaction retenue : vérifie que les fichiers viennent bien du même jeu.")

    # 3. Articles référencés par ces transactions
    articles = pd.read_csv(paths[ARTICLES], dtype=str)
    sample_articles = articles[articles[ARTICLE_KEY].isin(article_ids)]
    sample_articles.to_csv(args.out_dir / ARTICLES, index=False)

    print(f"Clients      : {n}")
    print(f"Transactions : {kept_rows}")
    print(f"Articles     : {len(sample_articles)}")
    print(f"Écrit dans   : {args.out_dir}")


if __name__ == "__main__":
    main()
