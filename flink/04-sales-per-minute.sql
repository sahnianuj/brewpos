-- =====================================================================================================================
-- 04-sales-per-minute.sql : Story 4, "sales per store per minute"
-- =====================================================================================================================
--
-- WHAT THIS FILE DOES
--   Keeps a live count of orders and revenue for every store, for every minute, counted by WHEN THE ORDER WAS MADE
--   (event time), into the topic `sales_per_store_minute`. The Head Office screen's sales chart and store tiles read
--   it through the HQ bridge (story 7).
--
-- WHERE IT SITS
--
--   orders.raw --> 03-orders.sql --> orders --> [THIS FILE] --> sales_per_store_minute --> HQ bridge --> Head Office
--
-- THE PROBLEM IT SOLVES: OUTAGE ORDERS ARRIVE LATE
--   While a store's link is down it keeps selling (Act 1), but its orders only reach Kafka when the link comes back,
--   10 or 30 minutes later. Counted by ARRIVAL time, the chart would show no sales during the outage and then a spike.
--   That's wrong both times. Counted by EVENT time (created_at), every outage order lands in the minute the customer
--   actually paid, which is what really happened. The deck's event-time slide shows exactly this difference.
--
-- DESIGN DECISION: AN UPDATING AGGREGATE, NOT A WINDOW (design (a); design (b) is in 04b, for comparison)
--   A plain GROUP BY with no window never "closes" a minute. When a late order arrives, Flink simply updates the
--   count for the minute it was made in, even an hour later. So nothing is ever dropped, and there's no watermark to
--   tune. The cost: the output is not a list of final results but a stream of UPDATES. Each record means "the
--   latest value for this (store, minute)". That's why the topic is an upsert topic keyed by (store_id, minute), and
--   why consumers must keep the latest value per key, never add records up.
--   A tumbling window (04b) would emit each minute once and be done, but orders arriving after the window closed
--   are DROPPED, which is exactly the outage orders. Verified 2026-12-15: design (a) matched a Capella SQL++ count in
--   all 8 minutes, including the two outage minutes whose orders arrived 11 minutes late.
--
-- COUNTING RULES (from stories 2 and 3)
--   * One row per order first. `orders` holds one event per status change, simulator writes arrive twice, and after
--     an outage only an order's final state arrives. So: collapse to one row per (store_id, order_id) first, then
--     count. Never count PAID events.
--   * The minute is the order's created_at, rounded down to the minute, in UTC.
--
-- WATCH-OUTS
--   * State grows with every order ever seen (the inner GROUP BY remembers each order_id). Fine for a demo. In
--     production, set a state TTL (statement property sql.state-ttl, e.g. a few days) so old orders are forgotten.
--   * Re-applying the file restarts the job and recomputes from the start of `orders`. Harmless: it rewrites the
--     same keys with the same values.
--
-- HOW TO RUN
--   make flink-up FILE=04-sales-per-minute       creates the table (if missing), then (re)starts the job
--   make flink-down FILE=04-sales-per-minute     stops and deletes the job; the table and topic stay
--   Check it:  make flink-sql SNAPSHOT=1 SQL="SELECT * FROM sales_per_store_minute ORDER BY \`minute\`" ROWS=50
-- =====================================================================================================================


-- ---------------------------------------------------------------------------------------------------------------------
-- TABLE `sales_per_store_minute`: one row per (store, minute), kept up to date.
-- PRIMARY KEY + 'upsert' mode: each Kafka record REPLACES the previous value for its key, and the Kafka key is
-- (store_id, minute). NOT ENFORCED is required by Flink: it trusts the query to produce one value per key, and the
-- GROUP BY below guarantees that.
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-sales-table
CREATE TABLE IF NOT EXISTS `sales_per_store_minute` (
  `store_id` STRING NOT NULL,              -- part of the key, so it can't be NULL
  `minute`   TIMESTAMP_LTZ(3) NOT NULL,    -- the start of the minute the orders were MADE in (UTC)
  `orders`   BIGINT,                       -- distinct orders made in that minute
  `revenue`  DECIMAL(12, 2),               -- the sum of their totals. DECIMAL so money adds up exactly
  PRIMARY KEY (`store_id`, `minute`) NOT ENFORCED
)
WITH (
  'changelog.mode'       = 'upsert',         -- records are "latest value for this key", not new facts
  'key.format'           = 'avro-registry',  -- the key is the Avro record (store_id, minute)
  'value.format'         = 'avro-registry',
  'value.fields-include' = 'all',            -- store_id and minute repeated in the value: consumers can skip the key
  'kafka.retention.time' = '7 d'
);


-- ---------------------------------------------------------------------------------------------------------------------
-- THE JOB `brewpos-sales-per-minute`: a long-running query in two steps.
--   Step 1 (the inner SELECT): collapse `orders` to ONE row per order.
--   Step 2 (the outer SELECT): count those rows per store per minute.
-- Whenever a new event arrives, Flink updates step 1's row for that order and, if anything changed, re-emits the
-- affected minute's total. A duplicate event changes nothing, so it emits nothing new.
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-sales-per-minute
INSERT INTO `sales_per_store_minute`
SELECT
  store_id,
  FLOOR(created_at TO MINUTE)            AS `minute`,   -- e.g. 07:42:31 -> 07:42:00
  COUNT(*)                               AS orders,     -- step 1 left one row per order, so COUNT(*) = distinct orders
  CAST(SUM(total) AS DECIMAL(12, 2))     AS revenue
FROM (
  -- Step 1: one row per order, whichever and however many of its events have arrived.
  --   MIN(created_at): every event of an order carries the same createdAt. MIN makes the choice explicit and stable.
  --   MAX(total): an order's total doesn't normally change, but if a later event corrects it, take the larger one
  --               rather than double-counting.
  SELECT store_id, order_id, MIN(created_at) AS created_at, MAX(total) AS total
  FROM `orders`
  GROUP BY store_id, order_id
)
-- Step 2: no window, just a GROUP BY: the count for a minute stays open and updates when late orders arrive.
GROUP BY store_id, FLOOR(created_at TO MINUTE);
