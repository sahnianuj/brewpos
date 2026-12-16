-- Story 6: finance's sales per store for one day, read from the `orders` Iceberg table (Tableflow) - no ETL.
-- Run: make finance            (DuckDB via scripts/finance_query.py; $day is the UTC date, default today)
-- Counted by when orders were MADE (created_at), one row per order: `orders` holds one event per status change,
-- simulator writes arrive twice, and after an outage only an order's final state arrives - so never filter on PAID.
WITH per_order AS (
  SELECT store_id, order_id, MIN(created_at) AS created_at, MAX(total) AS total
  FROM orders
  GROUP BY store_id, order_id
)
SELECT store_id,
       COUNT(*)                     AS orders,
       CAST(SUM(total) AS DECIMAL(12, 2)) AS revenue,
       timezone('UTC', MIN(created_at)) AS first_order_utc,
       timezone('UTC', MAX(created_at)) AS last_order_utc
FROM per_order
WHERE CAST(timezone('UTC', created_at) AS DATE) = CAST($day AS DATE)
GROUP BY store_id
ORDER BY store_id;
