---
doc_id: glossaire_kpi
title: Glossaire des KPI de la mode retail
category: glossaire
type_objet: kpi
table: fact_sales
date: 2026-11-21
---

# Glossaire des KPI de la mode retail

Ce glossaire définit chaque indicateur utilisé par RetailBI-Copilot. Les formules s'appuient sur la table de faits `fact_sales` du schéma PostgreSQL `retail` (une ligne = une unité vendue) et, pour les indicateurs de stock, sur la table `fact_stock`, qui est synthétique.

## Chiffre d'affaires (CA)

Le chiffre d'affaires est la somme des prix des lignes de vente sur la période étudiée.

Formule : `CA = SUM(price)` sur `fact_sales`, filtré sur la période.

Attention : dans le jeu H&M, les prix sont normalisés sur une échelle relative et ne sont pas des euros. Le CA est donc un indice relatif. Il sert à comparer des périodes, des catégories ou des couleurs entre elles, mais pas à lire un montant absolu.

## Volume de ventes (unités)

Le volume de ventes est le nombre d'unités vendues sur la période.

Formule : `volume = COUNT(*)` sur `fact_sales`.

Une ligne correspond à un article acheté. Les lignes identiques répétées correspondent à plusieurs achats du même article, elles ne sont pas des doublons à supprimer.

## Prix moyen

Le prix moyen est la moyenne des prix des lignes de vente de la période.

Formule : `prix_moyen = AVG(price)`, ou `CA / volume`.

Comme les prix sont normalisés, le prix moyen est une valeur relative. Il est utile pour repérer l'effet de la remise ou du mix produit d'une période à l'autre.

## Clients actifs

Les clients actifs sont les clients distincts ayant au moins un achat sur la période.

Formule : `clients_actifs = COUNT(DISTINCT customer_key)`.

Ce nombre dépend de la période choisie : un client actif sur un an ne l'est pas forcément sur une semaine. Toujours préciser la fenêtre.

## Panier moyen (proxy)

Le jeu ne contient aucun identifiant de commande. Nous approchons un panier par le couple (client, jour) : toutes les lignes d'un même client le même jour forment un panier.

Formules : `paniers = COUNT(DISTINCT (customer_key, date_key))`, `panier_moyen = CA / paniers` et `articles_par_panier = volume / paniers`.

C'est une convention de travail, à annoncer dans toute réponse qui cite le panier moyen.

## Fréquence d'achat

La fréquence d'achat est le nombre moyen de jours d'achat par client actif sur la période.

Formule : `frequence = paniers / clients_actifs`, avec `paniers` défini comme pour le panier moyen.

## Croissance période sur période

La croissance compare une valeur à celle de la période précédente de même durée.

Formule : `croissance = (V_t - V_(t-1)) / V_(t-1)`, où V est le volume ou le CA.

Si `V_(t-1)` vaut zéro, la croissance n'est pas définie : ne pas afficher 100 %. Les périodes comparées doivent avoir la même durée et être complètes.

## Croissance glissante sur 4 semaines

La croissance glissante compare les 4 dernières semaines complètes aux 4 semaines qui les précèdent.

Formule : `croissance_4s = (V_4 dernières semaines - V_4 semaines précédentes) / V_4 semaines précédentes`.

C'est l'indicateur de base pour parler de produit ou de couleur en hausse. Les semaines suivent la convention ISO, voir les règles de période.

## Produit ou couleur en hausse

Un article, une catégorie ou une couleur est dit en hausse quand sa croissance glissante sur 4 semaines dépasse un seuil et que son volume reste significatif.

Règle : `croissance_4s > [seuil à fixer]` et `volume_4s >= [volume minimal à fixer]`.

Le volume minimal évite de signaler une hausse due à de très petits volumes. Les seuils sont à calibrer en séances 3 et 4 et à documenter avec les chiffres qui les justifient.

## Part de ventes (mix)

La part de ventes d'une catégorie est sa contribution aux ventes totales de la période.

Formule : `part = ventes_categorie / ventes_totales`, en volume ou en CA.

La somme des parts d'une même hiérarchie vaut 100 %. Préciser la hiérarchie utilisée : type de produit, groupe de produit, couleur ou gamme.

## Rotation du stock

La rotation du stock mesure combien de fois le stock est écoulé sur la période.

Formule : `rotation = unités vendues sur la période / stock moyen sur la période`.

Le stock de ce projet est synthétique, généré à partir des ventes réelles. La rotation est donc un indicateur de démonstration et doit être présentée comme telle.

## Couverture de stock (jours)

La couverture indique pendant combien de jours le stock actuel permet de servir la demande habituelle.

Formule : `couverture = stock courant / ventes moyennes par jour`, avec une fenêtre de référence de 28 jours.

Le stock est synthétique. Une couverture faible signale un risque de rupture, une couverture très élevée un risque de surstock.

## Couverture prévue (jours)

La couverture prévue remplace les ventes passées par les ventes prévues par le modèle de prévision.

Formule : `couverture_prevue = stock courant / ventes prévues par jour`.

Elle dépend de la qualité de la prévision, mesurée par la MAE. Une alerte de rupture prévue se déclenche quand cette couverture passe sous un seuil configurable.

## Taux de rupture

Le taux de rupture est la part des jours-article où le stock est nul.

Formule : `taux_rupture = jours-article à stock nul / jours-article observés`.

Le stock est synthétique : ce taux illustre le fonctionnement des alertes, il ne décrit pas une enseigne réelle.

## Taux d'écoulement (sell-through)

Le taux d'écoulement mesure la part du stock disponible qui a été vendue sur la période.

Formule : `sell_through = unités vendues / (unités vendues + stock de fin de période)`.

Il est compris entre 0 et 1. Un taux élevé indique un article qui part vite, un taux faible un article qui stagne.

## MAE de prévision

La MAE est l'erreur absolue moyenne entre les ventes prévues et les ventes réelles sur les semaines masquées lors d'un backtest.

Formule : `MAE = moyenne(|prévu - réel|)`. La variante en pourcentage est `WAPE = SUM(|prévu - réel|) / SUM(réel)`.

La MAE se juge toujours face à une méthode naïve, par exemple répéter la semaine précédente. Un modèle qui ne bat pas cette base n'apporte rien.

## Marge brute — non calculable

La marge brute ne peut pas être calculée avec ce jeu de données.

Le jeu ne contient ni coût d'achat ni remise. Le copilot doit répondre que le corpus ne permet pas de conclure, sans estimer de marge.

## Taux de retour — non disponible

Le taux de retour n'est pas disponible dans ce jeu de données.

Le jeu ne contient que des achats, aucun retour. Le copilot doit répondre que le corpus ne permet pas de conclure.
