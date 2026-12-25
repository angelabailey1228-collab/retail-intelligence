\set ON_ERROR_STOP 1
-- Run in psql on the dedicated project database after 00, 10, 20 and 30.
-- Every exercise is read-only. No household-level result is returned.
BEGIN READ ONLY;
SET LOCAL search_path = ri_mart, ri_core, ri_raw, public;

-- Q01 一条交易行算一单吗？
-- 购物篮是一次购买。先聚合到每篮一行，再求平均。
WITH cart AS (
    SELECT basket_id, COUNT(*) AS n_lines, SUM(sales_value) AS amount
    FROM ri_core.line
    GROUP BY basket_id
)
SELECT SUM(n_lines) AS n_lines, COUNT(*) AS orders, SUM(amount) AS sales,
       ROUND(AVG(amount), 2) AS aov,
       PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY amount) AS median_basket
FROM cart;

-- Q02 商品维表没匹配上，会少记多少收入？
-- 在左连接后检查商品键，不按品类是否为空来判断。
SELECT COUNT(*) AS unmatched_lines, COUNT(DISTINCT product_id) AS unknown_skus,
       SUM(sales_value) AS unmatched_sales
FROM ri_core.line
WHERE missing_product;

-- Q03 排除加油收入时，仅排除 FUEL 部门够吗？
-- 标志 gasoline 来自商品类型。未知商品留在“未识别为汽油”口径中。
SELECT SUM(sales_value) FILTER (WHERE gasoline) AS gas,
       SUM(sales_value) FILTER (WHERE gasoline AND department <> 'FUEL') AS gas_elsewhere,
       SUM(sales_value) FILTER (WHERE NOT gasoline) AS non_gas
FROM ri_core.line;

-- Q04 月度下降就意味着经营变差吗？
-- 先计算上月值，最后才筛选月份，避免跨月跳算。
WITH rates AS (
    SELECT month, sales,
           sales / EXTRACT(DAY FROM month + INTERVAL '1 month -1 day') AS per_day
    FROM ri_mart.monthly
), changes AS (
    SELECT month, sales, per_day,
           100 * (sales / NULLIF(LAG(sales) OVER w, 0) - 1) AS growth,
           100 * (per_day / NULLIF(LAG(per_day) OVER w, 0) - 1) AS daily_growth
    FROM rates WINDOW w AS (ORDER BY month)
)
SELECT month, sales, ROUND(per_day, 2) AS daily_sales,
       ROUND(growth, 2) AS monthly_pct, ROUND(daily_growth, 2) AS daily_pct
FROM changes
WHERE month IN (DATE '2017-02-01', DATE '2017-12-01')
ORDER BY month;

-- Q05 12 月增长主要来自人多、买得勤，还是每篮买得贵？
-- 先拆订单数和客单价，再把订单数拆为活跃户数及户均篮数。
-- 从未舍入的分子分母重算，避免用报表上四舍五入的客单价做反推。
WITH m AS (
    SELECT month, sales, households AS h, orders AS o,
           orders::numeric / households AS f, sales / orders AS t
    FROM ri_mart.monthly
)
SELECT a.sales - b.sales AS delta,
       ROUND((a.h - b.h) * (a.f + b.f) * (a.t + b.t) / 4, 2) AS active_effect,
       ROUND((a.f - b.f) * (a.h + b.h) * (a.t + b.t) / 4, 2) AS frequency_effect,
       ROUND((a.t - b.t) * (a.o + b.o) / 2, 2) AS ticket_effect
FROM m a JOIN m b ON a.month = b.month + INTERVAL '1 month'
WHERE a.month = DATE '2017-12-01';

-- Q06 哪两个部门解释了最多的净增额？
-- 先让全部部门参与分母；对头两名的筛选在窗口计算之后完成。
WITH d AS (
    SELECT department, change, SUM(change) OVER () AS total_change,
           ROW_NUMBER() OVER (ORDER BY change DESC, department) AS pos
    FROM ri_mart.department_bridge
    WHERE month = DATE '2017-12-01'
)
SELECT department, change,
       ROUND(100 * SUM(change) OVER () / NULLIF(total_change, 0), 2) AS top2_pct
FROM d WHERE pos <= 2
ORDER BY pos;

-- Q07 12 月复购率和 11 月至 12 月留存率为什么不同？
-- hh_month 的一行已经代表一户一个月。只把上月与下月在同一户上配对。
WITH nov AS (
    SELECT household_id FROM ri_core.hh_month WHERE month = DATE '2017-11-01'
), decm AS (
    SELECT household_id, orders FROM ri_core.hh_month WHERE month = DATE '2017-12-01'
)
SELECT COUNT(d.household_id) AS dec_active,
       COUNT(*) FILTER (WHERE d.orders >= 2) AS repeat_hh,
       ROUND(100.0 * COUNT(*) FILTER (WHERE d.orders >= 2) / COUNT(d.household_id), 2) AS repeat_pct,
       COUNT(n.household_id) AS nov_active,
       COUNT(*) FILTER (WHERE n.household_id IS NOT NULL AND d.household_id IS NOT NULL) AS retained_hh,
       ROUND(100.0 * COUNT(*) FILTER (WHERE n.household_id IS NOT NULL AND d.household_id IS NOT NULL)
             / COUNT(n.household_id), 2) AS retained_pct
FROM nov n FULL JOIN decm d ON n.household_id = d.household_id;

-- Q08 2 月首次出现的家庭，到 3 月和 12 月还有多少活跃？
-- 使用首月固定分母。把月份补齐，未回访的家庭也留在分母里。
WITH firsts AS (
    SELECT household_id, MIN(month) AS first_seen
    FROM ri_core.hh_month GROUP BY household_id
), calendar AS (
    SELECT h.household_id, m::date AS month
    FROM firsts h CROSS JOIN LATERAL GENERATE_SERIES(
        h.first_seen::timestamp, TIMESTAMP '2017-12-01', INTERVAL '1 month'
    ) AS t(m)
    WHERE h.first_seen = DATE '2017-02-01'
)
SELECT c.month, COUNT(*) AS cohort_size, COUNT(v.household_id) AS active,
       ROUND(100.0 * COUNT(v.household_id) / COUNT(*), 2) AS pct
FROM calendar c LEFT JOIN ri_core.hh_month v USING (household_id, month)
WHERE c.month IN (DATE '2017-03-01', DATE '2017-12-01')
GROUP BY c.month ORDER BY c.month;

-- Q09 高销售是否代表已覆盖足够多的消费者？
-- 将交易先压到家庭粒度；直接用明细做均值会给高频家庭更高权重。
WITH by_hh AS (
    SELECT household_id, SUM(sales) AS sales FROM ri_core.basket GROUP BY household_id
), profile_split AS (
    SELECT d.household_id IS NOT NULL AS profiled,
           COUNT(*) AS h, SUM(a.sales) AS revenue, AVG(a.sales) AS avg_revenue
    FROM by_hh a LEFT JOIN ri_raw.demographics d USING (household_id)
    GROUP BY 1
)
SELECT profiled, h, ROUND(100.0 * h / SUM(h) OVER (), 2) AS hh_pct,
       revenue, ROUND(100.0 * revenue / SUM(revenue) OVER (), 2) AS sales_pct,
       ROUND(avg_revenue, 2) AS per_hh
FROM profile_split ORDER BY profiled DESC;

-- Q10 只维护前 20% 的家庭，历史销售排序能覆盖多少第四季度销售？
-- 边界上若同分，按尚余名额除以同分人数计入期望覆盖，避免按编号硬拆。
WITH ranked AS (
    SELECT monetary, future_sales,
           FLOOR(0.2 * COUNT(*) OVER ()) AS quota,
           RANK() OVER (ORDER BY monetary DESC) - 1 AS ahead,
           COUNT(*) OVER (PARTITION BY monetary) AS ties
    FROM ri_core.hh_features
), assigned AS (
    SELECT *, GREATEST(0, LEAST(1, (quota - ahead)::numeric / ties)) AS w
    FROM ranked
)
SELECT COUNT(*) AS pool, ROUND(SUM(w), 0) AS seats, SUM(future_sales) AS denominator,
       ROUND(100 * SUM(w * future_sales) / NULLIF(SUM(future_sales), 0), 2) AS coverage_pct
FROM assigned;

-- Q11 两家头部门店的销售差距，应归给篮数还是客单价？
-- 对称分解使用两期或两店的均值分摊交互项。
WITH s AS (
    SELECT store_id, orders, sales, sales / orders AS ticket
    FROM ri_mart.store_summary WHERE store_id IN (367, 406)
)
SELECT a.sales - b.sales AS sales_gap,
       ROUND((a.orders - b.orders) * (a.ticket + b.ticket) / 2, 2) AS order_effect,
       ROUND((a.ticket - b.ticket) * (a.orders + b.orders) / 2, 2) AS ticket_effect
FROM s a CROSS JOIN s b
WHERE a.store_id = 367 AND b.store_id = 406;

-- Q12 前九个月关联最强的一组品类，在第四季度仍经常同篮吗？
-- 先按训练期提升度挑选，不能按第四季度表现反向筛选。
SELECT a, b, ab, n_a, n_b, support, confidence, reverse_confidence, lift,
       q4_ab, q4_confidence, q4_lift
FROM ri_mart.rules ORDER BY lift DESC, a, b LIMIT 1;

-- Q13 在有足够观察次数的品类里，自有品牌的复选率有多高？
-- 每次转移对应同一家庭、同品类内相邻的两次单一品牌类型购物篮。
SELECT category, transitions, households, ROUND(100 * repeat_share, 2) AS repeat_pct
FROM ri_mart.brand_flow WHERE source = 'Private'
ORDER BY transitions DESC, category LIMIT 3;

-- Q14 如何评估“家庭等值、日期范围”查询的索引？
-- 此题显示当前执行计划，建设前后的原始计划见 output/plan_*.txt。
EXPLAIN (ANALYZE, BUFFERS, TIMING OFF)
SELECT SUM(sales_value) FROM ri_core.line
WHERE household_id = 900 AND day >= DATE '2017-10-01';

ROLLBACK;
