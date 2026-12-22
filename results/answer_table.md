# Round 2 answer table — Zippto Night Owl

Track: Data Analyst (Gen AI) · Build. Data window: 2026-08-03 onward; launch window begins 2026-09-28 IST.
Query IDs in the last column map to `results/answer_queries.sql`; the query pack is reproduced below the answer table.

| Q | Answer | Calculation / definition |
|---:|---|---|
| 1 | 316,981 | Q01: One row per order_id; keep status DELIVERED; exclude test orders; canonicalize city. |
| 2 | Bengaluru ₹32,123,771.74; Mumbai ₹29,164,027.49; Gurugram ₹17,017,372.66; Hyderabad ₹16,815,852.52 | Q02: Sum delivered GMV less linked refund amount, grouped by original delivered order city; descending rank. |
| 3 | 16.89% | Q03: Count orders created 00:00–03:59 IST divided by all cleaned delivered orders since 2026-09-28. |
| 4 | Night ₹475.08; day ₹575.30 | Q04: Mean gross GMV on cleaned delivered orders, split by local order-creation hour; refunds do not change AOV. |
| 5 | Night 80.31%; day 66.58% | Q05: Delivered minutes <= promised minutes on cleaned delivered orders. |
| 6 | Night ₹-25.62; day ₹94.88 | Q06: Net revenue = 22% × (GMV − discount + linked negative refunds) + delivery fee; subtract rider and ₹7 packaging. For night, subtract ₹2,300 × every enabled store-night since launch (including zero-order store-nights), then divide by night orders. |
| 7 | Hyderabad (₹-56.49/order) | Q07: City-level night contribution includes every night-enabled store-night, including zero-order nights. |
| 8 | 85.72% | Q08: Among customers with >=1 cleaned delivered night order since launch, share with >=2. |
| 9 | Night 2.72%; day 1.81% | Q09: Linked refund amount / original delivered GMV; attributed to original order city and IST time band. |
| 10 | 3,702 | Q10: Extra rows beyond one per order_id, deduplicated before status filtering; by status: {'CANCELLED': 102, 'DELIVERED': 3477, 'REFUNDED': 123}. -R refund events retain their own IDs. |
| 11 | 102,224 | Q11: Count raw created_at values ending in Z, before deduplication and test filtering. |
| 12 | Free delivery 0.7467; control 0.6501; lift +14.85% | Q12: Intention-to-treat denominator includes every assigned customer, including zero-night-order users; lift = treatment/control - 1. |

## DuckDB queries

Run from the project root after extracting the raw challenge zip to `data/raw/unpacked/` for Q10 and Q11.

```sql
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
```

## City net GMV

|   rank | city      |   delivered_orders |           gmv |    refunds |       net_gmv |
|-------:|:----------|-------------------:|--------------:|-----------:|--------------:|
|      1 | Bengaluru |              58749 | 32,768,928.70 | 645,156.96 | 32,123,771.74 |
|      2 | Mumbai    |              53326 | 29,750,190.00 | 586,162.51 | 29,164,027.49 |
|      3 | Gurugram  |              31009 | 17,351,666.92 | 334,294.26 | 17,017,372.66 |
|      4 | Hyderabad |              30642 | 17,133,019.82 | 317,167.30 | 16,815,852.52 |

## Night contribution margin by city

| city      |   night_orders |          gmv |    refunds |   variable_contribution_total |   night_customers |   night_store_fixed_cost |   fully_loaded_contribution_total |   fully_loaded_contribution_per_order |   variable_contribution_per_order |
|:----------|---------------:|-------------:|-----------:|------------------------------:|------------------:|-------------------------:|----------------------------------:|--------------------------------------:|----------------------------------:|
| Hyderabad |           5061 | 2,420,228.80 |  58,201.10 |                    238,499.58 |              1560 |               524,400.00 |                       -285,900.42 |                                -56.49 |                             47.12 |
| Gurugram  |           5239 | 2,469,618.56 |  67,463.41 |                    234,978.10 |              1583 |               524,400.00 |                       -289,421.90 |                                -55.24 |                             44.85 |
| Mumbai    |           8973 | 4,243,680.65 | 119,528.61 |                    404,482.13 |              2736 |               524,400.00 |                       -119,917.87 |                                -13.36 |                             45.08 |
| Bengaluru |          10070 | 4,806,626.25 | 133,805.16 |                    467,947.14 |              3089 |               524,400.00 |                        -56,452.86 |                                 -5.61 |                             46.47 |

## Experiment: treatment effects

| metric                                      |   treatment_mean |   control_mean |   difference |   ci_low |   ci_high |   p_value |   relative_lift_pct | unit              |   treatment_n |   control_n |
|:--------------------------------------------|-----------------:|---------------:|-------------:|---------:|----------:|----------:|--------------------:|:------------------|--------------:|------------:|
| Night conversion                            |           21.528 |         21.175 |        0.353 |   -0.431 |     1.137 |     0.377 |               1.668 | percentage points |         21098 |       20902 |
| Night orders per assigned user              |            0.747 |          0.650 |        0.097 |    0.067 |     0.126 |     0.000 |              14.855 | orders/user       |         21098 |       20902 |
| AOV among night-ordering users              |          473.893 |        474.338 |       -0.445 |   -6.448 |     5.558 |     0.884 |              -0.094 | INR/order         |          4542 |        4426 |
| Variable contribution per assigned user     |           25.708 |         38.442 |      -12.734 |  -14.347 |   -11.121 |     0.000 |             -33.125 | INR/user          |         21098 |       20902 |
| Fully-loaded contribution per assigned user |          -24.131 |        -11.606 |      -12.525 |  -14.164 |   -10.885 |     0.000 |             107.916 | INR/user          |         21098 |       20902 |

See `results/weekly_experiment.csv` for the week-by-week treatment pattern and `report/cfo_memo.md` for the decision memo.