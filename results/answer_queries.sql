-- Zippto Night Owl answer queries (DuckDB)
-- Run from the project root. The cleaned order CSV already contains one clean
-- delivered row per order, IST hour bands, linked refund amounts and costs.
CREATE OR REPLACE VIEW clean_delivered AS
SELECT * FROM read_csv_auto('data/processed/clean_delivered_orders.csv.gz', header = true);

CREATE OR REPLACE VIEW city_hour_economics AS
SELECT * FROM read_csv_auto('results/city_hour_economics.csv', header = true);

-- Q01. Clean delivered orders across all weeks.
SELECT COUNT(DISTINCT order_id) AS delivered_orders
FROM clean_delivered;

-- Q02. Net GMV by city since launch. Refund amounts are positive in the
-- cleaned table and were linked to the original delivered order.
SELECT city,
       COUNT(DISTINCT order_id) AS delivered_orders,
       SUM(gmv) AS gmv,
       SUM(refund_amount) AS refund_amount,
       SUM(net_gmv) AS net_gmv
FROM clean_delivered
WHERE since_launch = TRUE
GROUP BY city
ORDER BY net_gmv DESC;

-- Q03. Share of delivered orders created in the 00:00-03:59 IST window.
SELECT 100.0 * COUNT(*) FILTER (WHERE hour_band = 'Night') / COUNT(*) AS night_order_share_pct
FROM clean_delivered
WHERE since_launch = TRUE;

-- Q04. Gross GMV AOV for night and day orders.
SELECT hour_band, AVG(gmv) AS average_order_value_inr
FROM clean_delivered
WHERE since_launch = TRUE
GROUP BY hour_band
ORDER BY hour_band;

-- Q05. On-time delivery rate, using delivered minutes <= promised minutes.
SELECT hour_band,
       100.0 * AVG(CASE WHEN delivered_minutes <= promised_minutes THEN 1.0 ELSE 0.0 END) AS on_time_pct
FROM clean_delivered
WHERE since_launch = TRUE
GROUP BY hour_band
ORDER BY hour_band;

-- Q06. Overall night/day contribution margin per delivered order. The night
-- fixed cost is read from city_hour_economics and includes zero-order nights.
WITH band_totals AS (
    SELECT hour_band, COUNT(*) AS orders, SUM(variable_contribution) AS variable_contribution
    FROM clean_delivered
    WHERE since_launch = TRUE
    GROUP BY hour_band
), fixed_cost AS (
    SELECT SUM(fixed_store_cost) AS night_fixed_cost
    FROM city_hour_economics
    WHERE hour_band = 'Night'
)
SELECT b.hour_band,
       (b.variable_contribution - CASE WHEN b.hour_band = 'Night' THEN f.night_fixed_cost ELSE 0 END) / b.orders AS contribution_per_order_inr
FROM band_totals b CROSS JOIN fixed_cost f
ORDER BY b.hour_band;

-- Q07. City with the most negative fully-loaded night contribution/order.
SELECT city,
       SUM(variable_contribution_total) AS variable_contribution,
       SUM(fixed_store_cost) AS night_store_fixed_cost,
       (SUM(variable_contribution_total) - SUM(fixed_store_cost)) / SUM(orders) AS contribution_per_night_order_inr
FROM city_hour_economics
WHERE hour_band = 'Night'
GROUP BY city
ORDER BY contribution_per_night_order_inr ASC;

-- Q08. Of night-ordering customers, share with two or more night orders.
WITH customer_nights AS (
    SELECT customer_id, COUNT(DISTINCT order_id) AS night_orders
    FROM clean_delivered
    WHERE since_launch = TRUE AND hour_band = 'Night'
    GROUP BY customer_id
)
SELECT 100.0 * COUNT(*) FILTER (WHERE night_orders >= 2) / COUNT(*) AS night_repeat_rate_pct
FROM customer_nights;

-- Q09. Refund GMV as a share of original delivered GMV, by IST time band.
SELECT hour_band,
       100.0 * SUM(refund_amount) / SUM(gmv) AS refund_rate_pct
FROM clean_delivered
WHERE since_launch = TRUE
GROUP BY hour_band
ORDER BY hour_band;

-- Q10. Raw duplicate event rows removed. First extract the included bundle:
-- Expand-Archive data/raw/zippto_night_owl_v1.1.zip data/raw/unpacked
SELECT COUNT(*) - COUNT(DISTINCT order_id) AS duplicate_extra_rows
FROM read_csv_auto('data/raw/unpacked/orders.csv', header = true);

-- Q11. Raw rows whose timestamp text is explicitly UTC-stamped with Z.
SELECT COUNT(*) AS raw_utc_stamped_rows
FROM read_csv_auto('data/raw/unpacked/orders.csv', header = true)
WHERE ends_with(created_at, 'Z');

-- Q12. Night orders per assigned user; all assigned users stay in the
-- denominator, including users with no delivered night order.
CREATE OR REPLACE VIEW assignments AS
SELECT * FROM read_csv_auto('data/processed/assignments.csv', header = true);

SELECT a.experiment_group,
       COUNT(o.order_id) AS night_orders,
       COUNT(DISTINCT a.customer_id) AS assigned_users,
       COUNT(o.order_id) * 1.0 / COUNT(DISTINCT a.customer_id) AS night_orders_per_assigned_user
FROM assignments a
LEFT JOIN clean_delivered o
  ON o.customer_id = a.customer_id
 AND o.since_launch = TRUE
 AND o.hour_band = 'Night'
WHERE a.experiment_group IN ('free_delivery', 'control')
GROUP BY a.experiment_group
ORDER BY a.experiment_group;
