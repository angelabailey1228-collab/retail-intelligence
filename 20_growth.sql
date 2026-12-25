\set ON_ERROR_STOP 1
BEGIN;
SET search_path=ri_mart,ri_core,ri_raw,public;
-- Two-level symmetric midpoint decomposition, including changing calendar length.
CREATE TABLE bridge AS
WITH components AS (
 SELECT month,sales,orders,households,extract(day FROM month+interval '1 month -1 day') AS days,
 orders::numeric/households f,sales/orders t FROM monthly
), pairs AS (
 SELECT a.*,b.sales AS s0,b.orders AS o0,b.households AS h0,b.f AS f0,b.t AS t0,b.days AS d0
 FROM components a JOIN components b ON a.month=b.month+interval '1 month')
SELECT month,sales-s0 AS change,round(100*(sales/s0-1),2) AS pct_change,
 round((households-h0)*(f+f0)*(t+t0)/4,2) AS active_effect,
 round((f-f0)*(households+h0)*(t+t0)/4,2) AS frequency_effect,
 round((t-t0)*(orders+o0)/2,2) AS ticket_effect,
 round(sales/days,2) AS per_day,round(100*((sales/days)/(s0/d0)-1),2) AS daily_pct_change
FROM pairs;
-- Full category spine records missing sales as 0 only inside the observed panel.
CREATE TABLE department_bridge AS
WITH m AS (SELECT month,department,sum(sales) AS sales FROM bi_mix GROUP BY 1,2),
grid AS (SELECT month,department FROM monthly CROSS JOIN (SELECT DISTINCT department FROM m) d),
d AS (SELECT month,department,coalesce(sales,0) AS sales,coalesce(sales,0)-lag(coalesce(sales,0))
 OVER(PARTITION BY department ORDER BY month) AS change FROM grid LEFT JOIN m USING(month,department))
SELECT month,department,sales,change,rank() OVER(PARTITION BY month ORDER BY abs(change) DESC) AS abs_rank
FROM d WHERE change IS NOT NULL;
CREATE TABLE cohort AS
WITH h AS (SELECT household_id,min(month) AS first_seen FROM hh_month GROUP BY 1),
g AS (SELECT h.*,g.m::date AS month FROM h CROSS JOIN LATERAL generate_series(h.first_seen::timestamp,
 timestamp '2017-12-01',interval '1 month') g(m))
SELECT first_seen,month,extract(month FROM age(month,first_seen))::int AS age_month,
 count(*) AS cohort_size,count(hm.household_id) AS active,
 round(count(hm.household_id)::numeric/count(*),6) AS retention
FROM g LEFT JOIN hh_month hm USING(month,household_id) GROUP BY 1,2;
CREATE TABLE lifecycle AS
WITH s AS (SELECT *,lag(month) OVER(PARTITION BY household_id ORDER BY month) AS prev_month FROM hh_month)
SELECT month,CASE WHEN prev_month IS NULL THEN 'first_observed' WHEN month=prev_month+interval '1 month'
 THEN 'retained' ELSE 'reactivated' END AS state,count(*) households,sum(sales) sales FROM s GROUP BY 1,2;
CREATE TABLE rfm AS
WITH scores AS (
 SELECT *,ceil(5*cume_dist() OVER(ORDER BY recency DESC)) r,
 ceil(5*cume_dist() OVER(ORDER BY frequency)) f,ceil(5*cume_dist() OVER(ORDER BY monetary)) m FROM hh_features
), tiers AS (
 SELECT *,CASE WHEN r>=4 AND f>=4 AND m>=4 THEN 'core'
 WHEN r<=2 AND (f>=4 OR m>=4) THEN 'lapsed_high'
 WHEN r>=4 AND f<=2 THEN 'recent_light'
 WHEN r<=2 THEN 'inactive' ELSE 'maintain' END tier FROM scores)
SELECT tier,count(*) households,round(avg(recency),1) recency,round(avg(frequency),2) frequency,
 round(avg(monetary),2) monetary,round(avg(deal_share),4) deal_share,round(avg(private_share),4) private_share,
 round(avg((future_orders>0)::int),4) q4_return,round(avg(future_sales),2) q4_spend FROM tiers GROUP BY 1;
CREATE TABLE store_summary AS
SELECT store_id,count(distinct household_id) households,count(*) orders,sum(sales) sales,
 round(avg(sales),2) aov,sum(coalesce(nongas_sales,0)) AS nongas_sales
FROM basket GROUP BY 1;
CREATE TABLE departments AS
SELECT department,sum(sales_value) AS sales,count(*) AS lines,count(DISTINCT basket_id) orders,
 sum(sales_value) FILTER(WHERE NOT gasoline) AS nongas_sales,
 round(avg(deal::int),6) AS deal_share,
 round(avg((brand='Private')::int),6) AS private_line_share
FROM line GROUP BY 1;
CREATE TABLE profile AS
WITH h AS (SELECT household_id,sum(sales) sales,count(*) baskets FROM basket GROUP BY 1)
SELECT coalesce(age,'[not observed]') AS age_band,count(*) households,sum(sales) sales,
 round(avg(sales),2) avg_sales,round(avg(baskets),2) avg_baskets FROM h LEFT JOIN demographics USING(household_id) GROUP BY 1;
COMMIT;
\copy (SELECT * FROM bridge ORDER BY month) TO 'output/bridge.csv' CSV HEADER
\copy (SELECT * FROM department_bridge ORDER BY month,abs_rank,department) TO 'output/department_bridge.csv' CSV HEADER
\copy (SELECT * FROM cohort ORDER BY 1,2) TO 'output/cohort.csv' CSV HEADER
\copy (SELECT * FROM lifecycle ORDER BY 1,2) TO 'output/lifecycle.csv' CSV HEADER
\copy (SELECT * FROM rfm ORDER BY tier) TO 'output/rfm.csv' CSV HEADER
\copy (SELECT * FROM store_summary ORDER BY sales DESC,1) TO 'output/store_summary.csv' CSV HEADER
\copy (SELECT * FROM departments ORDER BY sales DESC) TO 'output/departments.csv' CSV HEADER
\copy (SELECT * FROM profile ORDER BY age_band) TO 'output/profile.csv' CSV HEADER
