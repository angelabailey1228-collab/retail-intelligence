\set ON_ERROR_STOP 1
BEGIN;
SET search_path=ri_core,ri_raw,public;
-- New York offset for this pinned 2017 file only. Explicit DST bounds allow portable builds without tzdata.
-- Preserve original money, unknown items and zero quantity. A promotion is not a sale.
CREATE TABLE line AS
WITH src AS (
 SELECT t.*, (transaction_timestamp - CASE WHEN transaction_timestamp>=timestamp '2017-03-12 07:00' AND transaction_timestamp<timestamp '2017-11-05 06:00' THEN interval '4 hours' ELSE interval '5 hours' END)::date AS day
 FROM transactions t
)
SELECT s.*, date_trunc('month',day)::date AS month, p.brand,
 coalesce(nullif(trim(p.department),''),'[Unknown]') department,
 coalesce(nullif(trim(p.product_category),''),'[Unknown]') category,
 p.product_type, p.product_id IS NULL AS missing_product,
 coalesce(p.product_type LIKE 'GASOLINE%',false) AS gasoline,
 (coalesce(retail_disc,0)+coalesce(coupon_disc,0)+coalesce(coupon_match_disc,0)>0) AS deal
FROM src s LEFT JOIN products p USING(product_id);
ANALYZE line;
-- Reproducible comparison of the same lookup on this database.
\o output/plan_before.txt
EXPLAIN (ANALYZE,BUFFERS,TIMING OFF) SELECT sum(sales_value) FROM line WHERE household_id=900 AND day >= DATE '2017-10-01';
\o
CREATE INDEX line_hh_day ON line(household_id,day) INCLUDE (sales_value);
CREATE INDEX line_basket ON line(basket_id);
\o output/plan_after.txt
EXPLAIN (ANALYZE,BUFFERS,TIMING OFF) SELECT sum(sales_value) FROM line WHERE household_id=900 AND day >= DATE '2017-10-01';
\o
CREATE TABLE basket AS
SELECT basket_id,household_id,store_id,month,day,week,count(*) AS lines,sum(sales_value) AS sales,
 sum(sales_value) FILTER(WHERE NOT gasoline) AS nongas_sales, bool_or(deal) AS any_deal
FROM line GROUP BY 1,2,3,4,5,6;
ALTER TABLE basket ADD PRIMARY KEY(basket_id);
CREATE INDEX basket_month_hh ON basket(month,household_id);
ANALYZE basket;
CREATE TABLE hh_month AS
SELECT month,household_id,count(*) AS orders,sum(sales) AS sales
FROM basket GROUP BY 1,2;
ALTER TABLE hh_month ADD PRIMARY KEY(month,household_id);
CREATE TABLE ri_mart.monthly AS
WITH m AS (
 SELECT a.month,count(*) households,sum(a.orders)::int orders,sum(a.sales) sales,
 count(*) FILTER(WHERE a.orders>=2) rep,count(b.household_id) retained
 FROM hh_month a LEFT JOIN hh_month b ON a.household_id=b.household_id AND b.month=a.month-interval '1 month'
 GROUP BY 1)
SELECT month,households,orders,sales,round(sales/orders,6) aov,round(orders::numeric/households,6) frequency,
 round(rep::numeric/households,8) repeat_rate,
 round(retained::numeric/lag(households) OVER(ORDER BY month),8) retention
FROM m;
CREATE TABLE ri_mart.bi_mix AS
SELECT month,store_id, department,sum(sales_value) sales,count(*) AS lines FROM line GROUP BY 1,2,3;
CREATE TABLE hh_features AS
WITH shops AS (
 SELECT household_id,store_id,count(*) AS visits FROM basket WHERE month<date '2017-10-01' GROUP BY 1,2
), loyalty AS (SELECT household_id,max(visits)/sum(visits) top_store_share FROM shops GROUP BY 1),
pre AS (
 SELECT household_id,date '2017-10-01'-max(day) recency,count(distinct basket_id) frequency,
 sum(sales_value) monetary,avg(deal::int) deal_share,avg((brand='Private')::int) private_share,
 count(distinct month) active_months FROM line WHERE month<date '2017-10-01' GROUP BY 1
),post AS (
 SELECT household_id, sum(sales) future_sales, count(*) future_orders FROM basket
 WHERE month>=date '2017-10-01' GROUP BY 1)
SELECT household_id,recency,frequency,monetary,deal_share,coalesce(private_share,
 (SELECT avg((brand='Private')::int) FROM line WHERE month<date '2017-10-01')) private_share,
 top_store_share,active_months,coalesce(future_sales,0) future_sales,coalesce(future_orders,0) future_orders
FROM pre JOIN loyalty USING(household_id) LEFT JOIN post USING(household_id);
COMMIT;
\copy (SELECT * FROM ri_mart.monthly ORDER BY month) TO 'output/monthly.csv' CSV HEADER
\copy (SELECT * FROM ri_mart.bi_mix ORDER BY 1,2,3) TO 'output/bi_mix.csv' CSV HEADER
\copy (SELECT * FROM ri_core.hh_features ORDER BY household_id) TO 'data/private/households.csv' CSV HEADER


