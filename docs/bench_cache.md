
| Seuil | Rappel (paires identiques servies) | Faux positifs SANS garde-fou | Faux positifs AVEC garde-fou |
| ---: | ---: | ---: | ---: |
| 0.85 | 12/15 | 7/15 | 0/15 |
| 0.90 | 10/15 | 2/15 | 0/15 |
| 0.93 | 9/15 | 0/15 | 0/15 |
| 0.95 | 8/15 | 0/15 | 0/15 |
| 0.97 | 4/15 | 0/15 | 0/15 |

Encodage d'une question : médiane 171 ms, max 490 ms (60 encodages, CPU).
Une question identique (après normalisation) est servie SANS encodage (recherche exacte, ~1 ms + réseau).
Paires : 15 identiques, 15 pièges (data/cache_pairs.json, rédigées à la main).

| | cosinus | même signature | question A | question B |
| --- | ---: | --- | --- | --- |
| = | 0.8437 | oui | Quel est le CA de septembre 2020 ? | Quel est le chiffre d'affaires de septembre 2020 ? |
| = | 0.9780 | oui | Quelles couleurs se vendent le plus ? | Quelles sont les couleurs les plus vendues ? |
| = | 0.8327 | oui | Top 5 des catégories par chiffre d'affaires en 2019 | Les 5 catégories qui ont fait le plus de CA en 2019 |
| = | 0.9893 | oui | Comment calcule-t-on le panier moyen ? | Comment est calculé le panier moyen ? |
| = | 0.9110 | oui | Quel est le panier moyen en août 2020 ? | Panier moyen d'août 2020 ? |
| = | 0.9670 | oui | Combien de clients actifs en juillet 2020 ? | Nombre de clients actifs en juillet 2020 |
| = | 0.8598 | oui | Quelle est la marge brute ? | Peux-tu me donner la marge brute ? |
| = | 0.7035 | oui | Évolution du CA par mois en 2019 | Comment évolue le chiffre d'affaires mois par mois en 2019 ? |
| = | 0.9770 | oui | Quels articles noirs se vendent le plus ? | Quels sont les articles noirs les plus vendus ? |
| = | 0.9387 | oui | Ventes de Menswear en 2019 | Quelles sont les ventes Menswear en 2019 ? |
| = | 0.9677 | oui | Que signifie la rotation du stock ? | Qu'est-ce que la rotation du stock ? |
| = | 0.9677 | oui | Quel canal rapporte le plus ? | Quel est le canal qui rapporte le plus ? |
| = | 0.8856 | oui | Combien d'unités vendues la semaine dernière ? | Nombre d'unités vendues la semaine dernière |
| = | 0.9655 | oui | Quel est le prix moyen en 2020 ? | Prix moyen sur 2020 ? |
| = | 0.9943 | oui | Quelles tranches d'âge achètent le plus ? | Quelles sont les tranches d'âge qui achètent le plus ? |
| ≠ | 0.9070 | non | Quel est le CA de septembre 2020 ? | Quel est le CA d'août 2020 ? |
| ≠ | 0.8682 | non | Quel est le CA de septembre 2020 ? | Quel est le CA de septembre 2019 ? |
| ≠ | 0.9290 | non | Top 5 des couleurs les plus vendues | Top 10 des couleurs les plus vendues |
| ≠ | 0.8928 | non | Quelles couleurs se vendent le plus ? | Quelles couleurs se vendent le moins ? |
| ≠ | 0.7637 | non | CA par couleur en 2019 | CA par catégorie en 2019 |
| ≠ | 0.7142 | non | CA par couleur en 2019 | Unités vendues par couleur en 2019 |
| ≠ | 0.7956 | non | Ventes de Menswear en 2019 | Ventes de Ladieswear en 2019 |
| ≠ | 0.6973 | non | CA d'hier | CA de la semaine dernière |
| ≠ | 0.8968 | non | Ventes des articles noirs | Ventes des articles hors noirs |
| ≠ | 0.8340 | non | Quel jour a fait le plus de CA en 2020 ? | Quel mois a fait le plus de CA en 2020 ? |
| ≠ | 0.6894 | non | Quelles catégories progressent ? | Quelles catégories reculent ? |
| ≠ | 0.6602 | non | Quel est le panier moyen ? | Quel est le prix moyen ? |
| ≠ | 0.7145 | non | Combien de clients actifs en juillet 2020 ? | Combien de paniers en juillet 2020 ? |
| ≠ | 0.8537 | non | Ventes du canal 1 en 2020 | Ventes du canal 2 en 2020 |
| ≠ | 0.8963 | non | Articles en rupture la semaine prochaine | Articles en rupture la semaine dernière |
