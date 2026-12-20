---
doc_id: regles_alertes_prevision
title: Règles des analyses avancées (hausses, prévision, alertes de stock)
category: regles
type_objet: regle
table: fact_stock
date: 2026-12-18
---

# Règles des analyses avancées : hausses, prévision et alertes de stock

Ces règles définissent les éléments en hausse, la prévision des ventes et les alertes de rupture de stock. Le copilote les cite quand il explique une alerte, une prévision ou une progression.

## Produits et couleurs en hausse

Un élément (article, couleur, catégorie, rayon...) est « en hausse » quand ses ventes moyennes par jour augmentent entre deux périodes complètes de même granularité : deux jours consécutifs, deux semaines (du lundi au dimanche), deux mois ou deux trimestres calendaires, ou les 28 derniers jours comparés aux 28 précédents. La croissance est calculée sur les unités vendues par jour, ce qui reste juste quand les deux périodes n'ont pas la même durée. Un seuil de volume minimal sur la première période (10 unités par défaut) écarte les pourcentages sans signification, par exemple passer de 1 à 4 ventes. La part de l'élément dans les ventes totales est donnée pour savoir s'il gagne du terrain sur l'ensemble.

## Prévision des ventes

La prévision utilise le lissage exponentiel saisonnier de Holt-Winters, additif, avec un cycle de 7 jours et une tendance amortie. Le niveau, la tendance et le profil de la semaine sont mis à jour chaque jour ; les quatre paramètres sont choisis pour chaque série dans une petite grille en minimisant l'erreur de prévision à un pas sur le passé uniquement. Avant l'ajustement, les pics isolés d'un jour (soldes, opérations ponctuelles) sont écrêtés à la médiane des 28 jours précédents plus trois écarts robustes : un pic imprévisible ne doit pas gonfler le niveau prévu des jours suivants. La qualité est mesurée par backtest : on masque les dernières semaines réelles, on prévoit à partir du passé seul et on compare avec les ventes réelles. L'erreur absolue moyenne (MAE, en unités par jour) doit être inférieure à celle de la base naïve, qui répète la semaine précédente jour pour jour.

## Alertes de rupture proche

Le stock est synthétique : H&M ne publie pas de stock. La table des stocks est générée par le script generate_stock.py avec une graine fixe, chaque ligne est marquée comme synthétique, et le stock est relevé chaque lundi pour les articles les plus vendus.

Le stock estimé du jour est le dernier relevé moins les unités vendues depuis ce relevé, sans descendre sous zéro. La couverture, en jours, est le stock estimé divisé par les ventes prévues par jour (moyenne des 7 prochains jours prévus). Un article est en alerte quand sa couverture est inférieure au seuil configuré (7 jours par défaut, variable ALERT_COVERAGE_DAYS). Il est en niveau critique sous la moitié du seuil, et en rupture quand le stock estimé est nul. La date de rupture estimée est la date du jour plus la couverture. Le copilote prévient : la décision de réapprovisionner reste humaine.
