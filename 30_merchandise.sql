\set ON_ERROR_STOP 1
BEGIN;
SET search_path=ri_mart,ri_core,ri_raw,public;
-- Cross-category candidates from Jan-Sep only. A basket contributes once to a category.
CREATE TEMP TABLE cat AS
SELECT DISTINCT basket_id,month>=date '2017-10-01' holdout,department||' / '||category AS item
FROM line WHERE quantity>0 AND sales_value>0 AND NOT gasoline AND category<>'[Unknown]'
AND department IN ('GROCERY','PRODUCE','MEAT','MEAT-PCKGD','DELI','PASTRY','DRUG GM','NUTRITION');
CREATE TEMP TABLE eligible AS SELECT item FROM cat WHERE NOT holdout GROUP BY 1 HAVING count(*)>=1000;
CREATE TEMP TABLE thin AS SELECT * FROM cat JOIN eligible USING(item);
CREATE INDEX ON thin(basket_id);
ANALYZE thin;
CREATE TEMP TABLE totals AS SELECT month>=date '2017-10-01' AS holdout,count(*) n FROM basket GROUP BY 1;
CREATE TEMP TABLE rates AS
WITH sizes AS (SELECT holdout,item,count(*) b FROM thin GROUP BY 1,2),
p AS (SELECT l.holdout,l.item a,r.item b,count(*) ab FROM thin l JOIN thin r ON l.basket_id=r.basket_id
 AND l.item<r.item GROUP BY 1,2,3)
SELECT p.*,s.b AS n_a,t.b AS n_b,round(ab::numeric/n,6) AS support,
 round(ab::numeric/s.b,6) AS confidence,round(ab::numeric/t.b,6) AS reverse_confidence,
 round(ab::numeric*n/s.b/t.b,4) AS lift
FROM p JOIN totals USING(holdout) JOIN sizes s ON s.holdout=p.holdout AND s.item=p.a
JOIN sizes t ON t.holdout=p.holdout AND t.item=p.b;
CREATE TABLE rules AS
WITH shortlist AS (SELECT * FROM rates WHERE NOT holdout AND ab>=250 ORDER BY lift DESC,a,b LIMIT 40)
SELECT x.a,x.b,x.ab,x.n_a,x.n_b,x.support,x.confidence,x.reverse_confidence,x.lift,
 coalesce(y.ab,0) AS q4_ab,y.n_a AS q4_n_a,y.n_b AS q4_n_b,y.support AS q4_support,
 y.confidence AS q4_confidence,y.lift AS q4_lift FROM shortlist x LEFT JOIN rates y ON y.holdout AND x.a=y.a AND x.b=y.b;
-- Same household, same category, successive unambiguous single-brand-type baskets.
CREATE TABLE brand_flow AS
WITH trips AS (
 SELECT household_id,category,basket_id,min(transaction_timestamp) ts,min(brand) AS choice
 FROM line WHERE department='GROCERY' AND quantity>0 AND brand IN ('Private','National') AND category<>'[Unknown]'
 GROUP BY 1,2,3 HAVING count(distinct brand)=1
), seq AS (
 SELECT *,lag(choice) OVER w AS source FROM trips WINDOW w AS (PARTITION BY household_id,category ORDER BY ts,basket_id)
)
SELECT category,source,count(*) transitions,count(distinct household_id) households,
 round(avg((source=choice)::int),5) repeat_share,round(avg((choice='Private')::int),5) next_private
FROM seq WHERE source IS NOT NULL GROUP BY 1,2 HAVING count(*)>=300;
-- Is the same item bought more often in cheaper weeks? Unit prices are conditional on purchase.
-- Select regularly observed single-unit grocery products, split price within SKU x store.
-- Local calendar coverage: week 1 has one observed date and week 53 has six.
-- Compare only weeks with all seven dates. Annual accounts and Q4 rules retain all weeks.
CREATE TABLE price_proxy AS
WITH pw AS (
 SELECT store_id,product_id,week,min(category) AS category,count(DISTINCT basket_id) AS n,
 percentile_disc(.5) WITHIN GROUP(ORDER BY sales_value) AS price,avg(deal::int) d
 FROM line WHERE department='GROCERY' AND quantity=1 AND sales_value>0
 AND week BETWEEN 2 AND 52 GROUP BY 1,2,3
), base AS (
 SELECT store_id,product_id,percentile_disc(.75) WITHIN GROUP(ORDER BY price) AS ref
 FROM pw GROUP BY 1,2 HAVING count(*)>=20
), strata AS (
 SELECT store_id,product_id,category,price<.9*ref low_price,count(*) weeks,avg(n) b,avg(d) deals
 FROM pw JOIN base USING(store_id,product_id) GROUP BY 1,2,3,4 HAVING count(*)>=4
)
SELECT a.category,count(*) cells,sum(a.weeks+b.weeks) AS observed_weeks,round(avg(a.b),3) low_baskets,
 round(avg(b.b),3) regular_baskets,round(avg(a.b-b.b),3) AS diff,round(avg(a.deals-b.deals),4) AS deal_diff
FROM strata a JOIN strata b USING(store_id,product_id,category)
WHERE a.low_price AND NOT b.low_price GROUP BY 1 HAVING count(*)>=5;
COMMIT;
\copy (SELECT * FROM rules ORDER BY lift DESC,a,b) TO 'output/rules.csv' CSV HEADER
\copy (SELECT * FROM brand_flow ORDER BY transitions DESC,category,source) TO 'output/brand_flow.csv' CSV HEADER
\copy (SELECT * FROM price_proxy ORDER BY cells DESC,category) TO 'output/price_proxy.csv' CSV HEADER
