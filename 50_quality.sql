\set ON_ERROR_STOP 1
SET search_path=ri_mart,ri_core,ri_raw,public;
CREATE OR REPLACE VIEW qa AS
WITH z AS (
 SELECT count(*) AS n, count(distinct household_id) h, count(distinct store_id) stores,
 sum(sales_value) sales, count(*) FILTER(WHERE quantity=0) AS zero_qty,
 count(*) FILTER(WHERE missing_product) no_dim,
 count(*) FILTER(WHERE day<date '2017-01-01' OR day>=date '2018-01-01') AS outside FROM line
)
SELECT k, actual, expected, actual IS NOT DISTINCT FROM expected AS passed FROM z
CROSS JOIN LATERAL (VALUES
 ('transactions',(SELECT count(*) FROM transactions)::numeric,1469307),
 ('promotions',(SELECT count(*) FROM promotions),20940529),
 ('line_preservation',n,1469307),('households',h,2469),('stores',stores,457),('out_of_window',outside,0),
 ('lines_zero_units_retained',zero_qty,8869),('lines_missing_dimension_retained',no_dim,4836),
 ('sales',sales,4596039.58),('basket_grain',(SELECT count(*) FROM basket),155848),
 ('basket_sales',(SELECT sum(basket.sales) FROM basket),sales),
 ('month_count',(SELECT count(*) FROM monthly),12),
 ('sum_monthly',(SELECT sum(monthly.sales) FROM monthly),sales),
 ('mix_sales',(SELECT sum(bi_mix.sales) FROM bi_mix),sales),
 ('promo_lines',(SELECT sum(lines) FROM placement),n),
 ('promo_sales',(SELECT sum(placement.sales) FROM placement),sales),
 ('feature_panel',(SELECT count(*) FROM hh_features),2446),
 ('rfm_panel',(SELECT sum(households) FROM rfm),2446),
 ('bridge_error_over_two_cents',(SELECT count(*) FROM bridge WHERE abs(change-active_effect-frequency_effect-ticket_effect)>.02),0),
 ('department_gap',(SELECT count(*) FROM (SELECT month,sum(change) AS net FROM department_bridge GROUP BY 1) c JOIN bridge d USING(month) WHERE net<>d.change),0),
 ('cohort_identity',(SELECT count(*) FROM cohort WHERE active>cohort_size OR (age_month=0 AND retention<>1)),0),
 ('campaign_grain',(SELECT sum(assigned) FROM campaign_results),6589),
 ('coupons',(SELECT redemptions FROM coupon_audit),2102),
 ('naive_coupon_rows',(SELECT naive_left_rows FROM coupon_audit),2169956),
 ('holdout_rules',(SELECT count(*) FROM rules),40)
) chk(k,actual,expected);
CREATE TEMP TABLE qa_now AS SELECT * FROM qa;
\copy (SELECT * FROM qa_now ORDER BY k) TO 'output/quality.csv' CSV HEADER
DO $$ BEGIN IF EXISTS (SELECT 1 FROM qa_now WHERE NOT passed) THEN
 RAISE EXCEPTION 'Data checks failed. Inspect quality.csv'; END IF; END $$;
\copy (SELECT table_schema,table_name,column_name,data_type,is_nullable FROM information_schema.columns WHERE table_schema IN ('ri_raw','ri_core','ri_mart') ORDER BY 1,2,ordinal_position) TO 'output/schema.csv' CSV HEADER
