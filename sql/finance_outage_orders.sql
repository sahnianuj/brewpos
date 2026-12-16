-- Story 6: "outage orders included" - every order a store made inside a time window (e.g. while its link was down),
-- as finance sees it in the Iceberg table. Run: make finance OUTAGE="2026-12-16T02:42,2026-12-16T02:56" STORE=10492
WITH per_order AS (
  SELECT store_id, order_id, MIN(created_at) AS created_at, MAX(total) AS total, MAX(channel) AS channel
  FROM orders
  GROUP BY store_id, order_id
)
SELECT store_id, order_id, timezone('UTC', created_at) AS created_at_utc, total, channel
FROM per_order
WHERE store_id = $store
  AND created_at >= CAST($start AS TIMESTAMPTZ) AND created_at < CAST($end AS TIMESTAMPTZ)
ORDER BY created_at;
