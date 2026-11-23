# Données brutes — jeu H&M Personalized Fashion Recommendations

Ce dossier contient **uniquement** un petit échantillon commité (`sample/`).
Les fichiers complets (plusieurs Go) restent sur ta machine et sont ignorés par Git.

## Licence

Le jeu provient d'une compétition Kaggle et est publié pour un usage non commercial et académique.
Relis les règles de la compétition avant tout dépôt : le dépôt GitHub doit rester **privé**, et on ne commite que l'échantillon.

## Télécharger les données

1. Crée un compte Kaggle et rejoins la compétition *H&M Personalized Fashion Recommendations*
   (https://www.kaggle.com/competitions/h-and-m-personalized-fashion-recommendations/data), en acceptant ses règles.
2. Télécharge `transactions_train.csv`, `articles.csv` et `customers.csv`.
3. Place les trois fichiers dans ce dossier (`data/raw/`). Git les ignore.

## Générer l'échantillon à commiter

```bash
pip install pandas
python scripts/make_sample.py --raw-dir data/raw --out-dir data/raw/sample --customers 1000
```

Le script tire 1 000 clients au hasard (graine fixée), garde toutes leurs transactions et les articles concernés,
puis écrit trois petits CSV cohérents entre eux dans `data/raw/sample/`.
Vérifie la taille obtenue (`du -sh data/raw/sample`) et ajuste `--customers` pour rester sous une dizaine de Mo.

## Données synthétiques

Le jeu ne fournit pas de niveaux de stock. La table `fact_stock` est générée plus tard par un script reproductible
et marquée `is_synthetic = true`. Elle ne se trouve pas dans ce dossier.
