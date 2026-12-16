-- =====================================================================
-- Clés, index et statistiques, posés après le chargement en masse.
-- =====================================================================

ALTER TABLE retail.dim_date     ADD CONSTRAINT pk_dim_date     PRIMARY KEY (date_key);
ALTER TABLE retail.dim_channel  ADD CONSTRAINT pk_dim_channel  PRIMARY KEY (channel_id);
ALTER TABLE retail.dim_article  ADD CONSTRAINT pk_dim_article  PRIMARY KEY (article_id);
ALTER TABLE retail.dim_customer ADD CONSTRAINT pk_dim_customer PRIMARY KEY (customer_key);
ALTER TABLE retail.fact_sales   ADD CONSTRAINT pk_fact_sales   PRIMARY KEY (sale_id);
ALTER TABLE retail.fact_stock   ADD CONSTRAINT pk_fact_stock   PRIMARY KEY (date_key, article_id);

ALTER TABLE retail.fact_sales
    ADD CONSTRAINT fk_sales_date     FOREIGN KEY (date_key)     REFERENCES retail.dim_date (date_key),
    ADD CONSTRAINT fk_sales_article  FOREIGN KEY (article_id)   REFERENCES retail.dim_article (article_id),
    ADD CONSTRAINT fk_sales_customer FOREIGN KEY (customer_key) REFERENCES retail.dim_customer (customer_key),
    ADD CONSTRAINT fk_sales_channel  FOREIGN KEY (channel_id)   REFERENCES retail.dim_channel (channel_id),
    ADD CONSTRAINT ck_sales_price    CHECK (price >= 0),
    ADD CONSTRAINT ck_sales_quantity CHECK (quantity > 0);

ALTER TABLE retail.fact_stock
    ADD CONSTRAINT fk_stock_date    FOREIGN KEY (date_key)   REFERENCES retail.dim_date (date_key),
    ADD CONSTRAINT fk_stock_article FOREIGN KEY (article_id) REFERENCES retail.dim_article (article_id),
    ADD CONSTRAINT ck_stock_units   CHECK (stock_units >= 0),
    ADD CONSTRAINT ck_stock_synth   CHECK (is_synthetic);

CREATE INDEX ix_sales_date     ON retail.fact_sales (date_key);
CREATE INDEX ix_sales_article  ON retail.fact_sales (article_id);
CREATE INDEX ix_sales_customer ON retail.fact_sales (customer_key);
CREATE INDEX ix_date_week      ON retail.dim_date (week_start_date);
CREATE INDEX ix_article_colour ON retail.dim_article (colour_group_name);
CREATE INDEX ix_article_group  ON retail.dim_article (product_group_name);

ANALYZE retail.dim_date;
ANALYZE retail.dim_channel;
ANALYZE retail.dim_article;
ANALYZE retail.dim_customer;
ANALYZE retail.fact_sales;
ANALYZE retail.fact_stock;
