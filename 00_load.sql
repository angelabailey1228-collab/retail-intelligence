-- psql, from repository root. Rebuild only these project-owned schemas in a dedicated database.
\set ON_ERROR_STOP 1
BEGIN;
DROP SCHEMA IF EXISTS ri_mart CASCADE;
DROP SCHEMA IF EXISTS ri_core CASCADE;
DROP SCHEMA IF EXISTS ri_raw CASCADE;
CREATE SCHEMA ri_raw;
CREATE SCHEMA ri_core;
CREATE SCHEMA ri_mart;
SET search_path=ri_raw,public;
CREATE TABLE transactions(household_id int NOT NULL, store_id int NOT NULL, basket_id bigint NOT NULL,
 product_id int NOT NULL, quantity int, sales_value numeric(14,2) NOT NULL,retail_disc numeric(14,2),
 coupon_disc numeric(14,2),coupon_match_disc numeric(14,2),week smallint,transaction_timestamp timestamp NOT NULL);
CREATE TABLE products(product_id int PRIMARY KEY,manufacturer_id int,department text,brand text,
 product_category text, product_type text,package_size text);
CREATE TABLE demographics(household_id int PRIMARY KEY,age text,income text,home_ownership text,
 marital_status text,household_size text,household_comp text,kids_count text);
CREATE TABLE campaigns(campaign_id int,household_id int, PRIMARY KEY(campaign_id,household_id));
CREATE TABLE campaign_descriptions(campaign_id int PRIMARY KEY, campaign_type text,start_date timestamp,end_date timestamp);
CREATE TABLE coupons(coupon_upc bigint,product_id int,campaign_id int);
CREATE TABLE coupon_redemptions(household_id int,coupon_upc bigint,campaign_id int,redemption_date timestamp);
CREATE TABLE promotions(product_id int,store_id int,display_location text,mailer_location text,week smallint);
\copy transactions from 'data/raw/transactions.csv' with (format csv,header match,encoding 'UTF8')
\copy products from 'data/raw/products.csv' with (format csv,header match,encoding 'UTF8')
\copy demographics from 'data/raw/demographics.csv' with (format csv,header match,encoding 'UTF8')
\copy campaigns from 'data/raw/campaigns.csv' with (format csv,header match,encoding 'UTF8')
\copy campaign_descriptions from 'data/raw/campaign_descriptions.csv' with (format csv,header match,encoding 'UTF8')
\copy coupons from 'data/raw/coupons.csv' with (format csv,header match,encoding 'UTF8')
\copy coupon_redemptions from 'data/raw/coupon_redemptions.csv' with (format csv,header match,encoding 'UTF8')
\copy promotions from 'data/raw/promotions.csv' with (format csv,header match,encoding 'UTF8')
ANALYZE transactions;
ANALYZE promotions;
SELECT count(*),count(distinct basket_id),sum(sales_value),min(transaction_timestamp),max(transaction_timestamp),min(week),max(week) FROM transactions;
SELECT display_location, count(*) FROM promotions GROUP BY 1 ORDER BY 1;
COMMIT;
