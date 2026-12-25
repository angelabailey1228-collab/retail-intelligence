\set ON_ERROR_STOP 1
BEGIN;
SET search_path=ri_mart,ri_core,ri_raw,public;
-- Semi-join first. Keep all placement rows for ever-observed SKU-stores,
-- including weeks with zero observed purchases. Do not inner-join line items to a fact table.
CREATE TEMP TABLE observed AS
SELECT store_id,product_id,count(distinct week) FILTER (WHERE week BETWEEN 2 AND 52) selling_weeks
FROM line GROUP BY 1,2;
CREATE UNIQUE INDEX ON observed(store_id,product_id);
ANALYZE observed;
CREATE TABLE ri_core.exposure AS
SELECT p.store_id,p.product_id,p.week,count(*) AS sources,
 bool_or(display_location NOT IN ('0','A')) AS display,
 bool_or(mailer_location<>'0') AS mailer
FROM promotions p JOIN observed o USING(store_id,product_id)
GROUP BY 1,2,3;
ALTER TABLE exposure ADD PRIMARY KEY(store_id,product_id,week);
ANALYZE exposure;
CREATE TABLE placement AS
WITH tagged AS (
 SELECT l.*, CASE WHEN e.sources IS NULL THEN 'Unmatched' WHEN e.display AND e.mailer THEN 'Both'
 WHEN e.display THEN 'Display' WHEN e.mailer THEN 'Mailer' ELSE 'Neither' END placement
 FROM line l LEFT JOIN exposure e USING(store_id,product_id,week))
SELECT placement,count(*) lines,sum(sales_value) sales,count(distinct basket_id) orders,round(avg(deal::int),6) deal_share
FROM tagged GROUP BY 1;
-- UPC x campaign x SKU is an eligibility bridge. Aggregate redemptions BEFORE connecting to households.
CREATE TABLE campaign_results AS
WITH red AS (SELECT campaign_id,household_id,count(*) uses FROM coupon_redemptions GROUP BY 1,2)
SELECT d.campaign_type,d.campaign_id,d.start_date::date AS starts,d.end_date::date AS ends,
 count(*) AS assigned,count(r.uses) AS redeemers,sum(coalesce(r.uses,0)) AS redemptions,
 round(avg((r.uses IS NOT NULL)::int),6) AS redemption_rate,
 d.start_date<date '2017-01-01' OR d.end_date>=date '2018-01-01' AS clipped
FROM campaigns c JOIN campaign_descriptions d USING(campaign_id)
LEFT JOIN red r USING(campaign_id,household_id) GROUP BY 1,2,3,4,9;
CREATE TABLE coupon_audit AS
WITH b AS (SELECT coupon_upc,campaign_id,count(*) AS eligible FROM coupons GROUP BY 1,2)
SELECT count(*) AS redemptions,sum(coalesce(eligible,1)) AS naive_left_rows,
 count(*) FILTER(WHERE eligible IS NULL) AS no_eligibility_record FROM coupon_redemptions LEFT JOIN b USING(coupon_upc,campaign_id);
-- Store x item panel. Match within store/item, admitting only repeated observations.
-- Keep weeks 2-52 throughout panel eligibility and calculations. The source's week 1
-- has one observed local date, while week 53 has six. Annual placement is unchanged.
DO $$ BEGIN
 IF (SELECT count(*) FROM (SELECT week FROM line WHERE week BETWEEN 2 AND 52
       GROUP BY week HAVING count(DISTINCT day)=7) x) <> 51 THEN
  RAISE EXCEPTION 'Recheck local trading-date coverage and the analytical week window';
 END IF;
END $$;
CREATE TEMP TABLE panel AS
WITH sell AS (
 SELECT store_id,product_id,week,sum(sales_value) AS s FROM line WHERE week BETWEEN 2 AND 52 GROUP BY 1,2,3
), family AS (
 SELECT store_id,category,week,sum(sales_value) AS total FROM line
 WHERE department='GROCERY' AND week BETWEEN 2 AND 52 GROUP BY 1,2,3
), targets AS (
 SELECT store_id,o.product_id,p.product_category AS category FROM observed o JOIN products p USING(product_id)
 WHERE selling_weeks>=16 AND p.department='GROCERY' AND p.product_category IS NOT NULL
)
SELECT t.*,g.week,coalesce(s.s,0) AS own,coalesce(f.total,0)-coalesce(s.s,0) AS other,
 coalesce(e.display,false) AS display,coalesce(e.mailer,false) AS mailer,
 coalesce(e.display OR e.mailer,false) AS marked,e.sources IS NULL AS no_record
FROM targets t CROSS JOIN generate_series(2,52) g(week)
LEFT JOIN sell s USING(store_id,product_id,week)
LEFT JOIN family f USING(store_id,category,week)
LEFT JOIN exposure e USING(store_id,product_id,week);
ANALYZE panel;
-- Distinguish the panel's missing schedules from the full-year unmatched transaction rate.
\copy (SELECT min(week) first_week,max(week) last_week,count(DISTINCT week) weeks,count(*) panel_rows,count(*) FILTER(WHERE no_record) unknown_rows,round(avg(no_record::int),6) unknown_share,count(*) FILTER(WHERE NOT marked AND NOT no_record) known_unmarked FROM panel) TO 'output/panel_audit.csv' CSV HEADER
-- 2x2 comparison with equal item-store weight, not a randomized factorial design.
CREATE TABLE placement_contrast AS
WITH m AS (
 SELECT store_id,product_id,avg(own) FILTER(WHERE NOT marked) base,
 avg(own) FILTER(WHERE display AND NOT mailer) disp,
 avg(own) FILTER(WHERE mailer AND NOT display) mail,
 avg(own) FILTER(WHERE mailer AND display) both_channels
 FROM panel GROUP BY 1,2
 HAVING count(*) FILTER(WHERE NOT marked)>=4 AND count(*) FILTER(WHERE display AND NOT mailer)>=2
 AND count(*) FILTER(WHERE mailer AND NOT display)>=2 AND count(*) FILTER(WHERE mailer AND display)>=2
)
SELECT count(*) AS matched_pairs,round(avg(base),3) AS base,round(avg(disp),3) AS display_only,
 round(avg(mail),3) AS mail_only,round(avg(both_channels),3) AS both_channels,
 round(avg(both_channels-disp-mail+base),3) AS interaction FROM m;
-- Isolated marked weeks surrounded by two unmarked weeks on both sides.
-- Report focal SKU, same-category siblings and post-week reversal separately.
CREATE TABLE event_study AS
WITH w AS (
 SELECT *,sum(marked::int) OVER (win ROWS BETWEEN 2 PRECEDING AND 2 FOLLOWING) marks,
 avg(own) OVER (win ROWS BETWEEN 2 PRECEDING AND 1 PRECEDING) pre,
 avg(own) OVER (win ROWS BETWEEN 1 FOLLOWING AND 2 FOLLOWING) post,
 avg(other) OVER (win ROWS BETWEEN 2 PRECEDING AND 1 PRECEDING) pre_other,
 avg(other) OVER (win ROWS BETWEEN 1 FOLLOWING AND 2 FOLLOWING) post_other
 FROM panel WINDOW win AS (PARTITION BY store_id,product_id ORDER BY week)
), clean AS (SELECT * FROM w WHERE marked AND marks=1 AND week BETWEEN 4 AND 50)
SELECT coalesce(category,'[ALL]') AS category,count(*) events,count(distinct store_id) stores,
 round(avg(pre),3) baseline,round(avg(own-pre),3) own_delta,round(avg(other-pre_other),3) sibling_delta,
 round(avg(post-pre),3) post_week_delta,
 round(avg(own-pre+other-pre_other+2*(post-pre+post_other-pre_other)),3) AS three_week_category_delta
FROM clean GROUP BY GROUPING SETS ((category),()) HAVING count(*)>=30;
COMMIT;
\copy (SELECT * FROM placement ORDER BY placement) TO 'output/placement.csv' CSV HEADER
\copy (SELECT * FROM placement_contrast) TO 'output/placement_contrast.csv' CSV HEADER
\copy (SELECT * FROM campaign_results ORDER BY campaign_id) TO 'output/campaign_results.csv' CSV HEADER
\copy (SELECT * FROM coupon_audit) TO 'output/coupon_audit.csv' CSV HEADER
\copy (SELECT * FROM event_study ORDER BY events DESC,category) TO 'output/event_study.csv' CSV HEADER

