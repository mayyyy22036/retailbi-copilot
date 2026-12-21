-- =====================================================================
-- RetailBI-Copilot : KPI automatisés (US-19) sur vue matérialisée
-- Exécuté par scripts/kpi_views.py --create (rôle administrateur).
--
-- Une ligne = un KPI de base pour (grain, période, canal) :
--   grain      : 'jour', 'semaine' (ISO, lundi), 'mois', 'annee'
--   channel_id : 0 = tous canaux, 1 ou 2 = un canal
-- Les formules reprennent MOT POUR MOT le glossaire (data/raw/corpus/glossaire_kpi.md) :
--   CA             = SUM(price)
--   volume         = COUNT(*)
--   paniers        = COUNT(DISTINCT (customer_key, date_key))
--   clients_actifs = COUNT(DISTINCT customer_key)
--   rotation       = unités vendues sur la période / stock moyen sur la période (stock SYNTHÉTIQUE)
-- Les ratios (prix moyen = CA / volume, panier moyen = CA / paniers, rotation) sont calculés par l'API
-- à partir de ces colonnes, pour rester justes quand on additionne plusieurs périodes.
-- =====================================================================

DROP MATERIALIZED VIEW IF EXISTS retail.mv_kpi;

CREATE MATERIALIZED VIEW retail.mv_kpi AS
WITH periodes AS (       -- chaque jour rattaché à sa période, pour chaque grain
    SELECT 'jour'::text AS grain, d.date_key, d.full_date AS period_start, d.full_date AS period_end
    FROM retail.dim_date d
    UNION ALL
    SELECT 'semaine', d.date_key, d.week_start_date, d.week_start_date + 6
    FROM retail.dim_date d
    UNION ALL
    SELECT 'mois', d.date_key, date_trunc('month', d.full_date)::date,
           (date_trunc('month', d.full_date) + interval '1 month - 1 day')::date
    FROM retail.dim_date d
    UNION ALL
    SELECT 'annee', d.date_key, make_date(d.year, 1, 1), make_date(d.year, 12, 31)
    FROM retail.dim_date d
),
calendrier AS (          -- jours couverts par les données dans chaque période (période complète ou non)
    SELECT grain, period_start, period_end, count(*) AS days_covered
    FROM periodes
    GROUP BY grain, period_start, period_end
),
articles_stockes AS (    -- articles suivis par le stock synthétique
    SELECT DISTINCT article_id FROM retail.fact_stock
),
ventes AS (
    SELECT p.grain, p.period_start, p.period_end, s.channel_id, s.date_key, s.customer_key, s.price,
           (st.article_id IS NOT NULL) AS article_stocke
    FROM retail.fact_sales s
    JOIN periodes p USING (date_key)
    LEFT JOIN articles_stockes st USING (article_id)
),
agregats AS (
    SELECT grain, period_start, period_end,
           COALESCE(channel_id, 0)::smallint             AS channel_id,
           SUM(price)                                    AS ca,
           COUNT(*)                                      AS volume,
           COUNT(DISTINCT (customer_key, date_key))      AS paniers,
           COUNT(DISTINCT customer_key)                  AS clients_actifs,
           COUNT(*) FILTER (WHERE article_stocke)        AS unites_articles_stockes
    FROM ventes
    GROUP BY GROUPING SETS ((grain, period_start, period_end, channel_id), (grain, period_start, period_end))
),
stock_semaine AS (       -- photo du lundi : stock total des articles suivis
    SELECT d.full_date AS week_start, SUM(st.stock_units) AS stock_total
    FROM retail.fact_stock st
    JOIN retail.dim_date d ON d.date_key = st.date_key
    GROUP BY d.full_date
),
stock_periode AS (       -- stock moyen = moyenne, sur les jours de la période, du stock de leur semaine
    SELECT p.grain, p.period_start, p.period_end,
           AVG(ss.stock_total)  AS stock_moyen,
           COUNT(ss.stock_total) AS stock_days
    FROM periodes p
    JOIN retail.dim_date d USING (date_key)
    LEFT JOIN stock_semaine ss ON ss.week_start = d.week_start_date
    GROUP BY p.grain, p.period_start, p.period_end
)
SELECT a.grain,
       a.period_start,
       a.period_end,
       a.channel_id,
       c.days_covered::int                              AS days_covered,
       (a.period_end - a.period_start + 1)::int         AS days_in_period,
       a.ca,
       a.volume,
       a.paniers,
       a.clients_actifs,
       a.unites_articles_stockes,
       sp.stock_moyen,
       COALESCE(sp.stock_days, 0)::int                  AS stock_days,
       now()                                            AS refreshed_at
FROM agregats a
JOIN calendrier c USING (grain, period_start, period_end)
LEFT JOIN stock_periode sp USING (grain, period_start, period_end)
WITH DATA;

-- Index unique : obligatoire pour REFRESH MATERIALIZED VIEW CONCURRENTLY (lecture possible pendant le rafraîchissement)
CREATE UNIQUE INDEX ux_mv_kpi ON retail.mv_kpi (grain, period_start, channel_id);

COMMENT ON MATERIALIZED VIEW retail.mv_kpi IS
    'KPI de base par grain (jour/semaine/mois/annee) et canal (0 = tous). Formules du glossaire. '
    'Stock synthétique : rotation de démonstration. Rafraîchir avec scripts/kpi_views.py --refresh.';
