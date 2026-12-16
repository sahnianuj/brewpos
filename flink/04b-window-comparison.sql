-- =====================================================================================================================
-- 04b-window-comparison.sql : Story 4, design (b): the "textbook" answer, kept only to show why it's wrong here
-- =====================================================================================================================
--
-- WHAT THIS FILE DOES
--   Counts orders per store per minute with a 1-minute TUMBLING WINDOW on created_at, into the topic
--   `sales_per_store_minute_window`. It answers the same question as 04-sales-per-minute.sql, the way most streaming
--   tutorials would. It's NOT part of the running pipeline: run it only during an outage test, next to design (a),
--   to count how many outage orders it loses. Then remove it.
--
-- WHY IT LOSES ORDERS
--   A tumbling window emits each minute ONCE, as a final result, when Flink's watermark passes the end of that minute.
--   The watermark on `orders` is "newest created_at seen, minus 5 seconds" (defined in 03-orders.sql). During an
--   outage the OTHER store (20873) keeps sending current orders, so the watermark keeps moving forward. When the dark
--   store's backlog finally arrives, its orders' minutes closed long ago: Flink treats them as LATE and DROPS them.
--   So the window shows a gap for the outage, and those orders are counted nowhere, ever. Design (a)'s updating
--   aggregate has no window to close, so it counts them in the right minute instead.
--   The comparison is the evidence for the design choice: "the window dropped N of N outage orders; the updating
--   count kept all of them".
--
-- WHERE IT SITS
--
--   orders --> 04-sales-per-minute.sql  --> sales_per_store_minute          (design a: kept, counts late orders)
--         \--> [THIS FILE]              --> sales_per_store_minute_window   (design b: comparison, drops late orders)
--
-- HOW TO RUN (only around an outage test)
--   make flink-up FILE=04b-window-comparison       before cutting the store's link
--   ... outage, then reconnect ...
--   make flink-sql SNAPSHOT=1 SQL="SELECT * FROM sales_per_store_minute_window WHERE store_id = '10492'" ROWS=50
--   make flink-down FILE=04b-window-comparison     afterwards: it uses compute while it runs
-- =====================================================================================================================


-- ---------------------------------------------------------------------------------------------------------------------
-- TABLE `sales_per_store_minute_window`: one row per (store, minute), written ONCE when the window closes.
-- 'append' mode, because a closed window is never updated. One day of retention: it's throwaway comparison data.
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-sales-window-table
CREATE TABLE IF NOT EXISTS `sales_per_store_minute_window` (
  `store_id` STRING,
  `minute`   TIMESTAMP_LTZ(3),     -- the window's start: the minute the counted orders were made in
  `orders`   BIGINT                -- distinct orders the window saw BEFORE it closed (late ones are missing)
)
WITH (
  'changelog.mode'       = 'append',
  'value.format'         = 'avro-registry',
  'kafka.retention.time' = '1 d'
);


-- ---------------------------------------------------------------------------------------------------------------------
-- THE JOB `brewpos-sales-window`. The two "set" lines below are statement properties (scripts/flink.py sends them):
--   sql.tables.scan.idle-timeout = 10 s
--       `orders` has 6 partitions but only 2 carry traffic (one per store). Flink's watermark is the MINIMUM across
--       partitions, so 4 silent partitions would hold it back forever and no window would ever close. After 10 s of
--       silence a partition is marked idle and ignored, so the watermark follows the busy ones.
--   sql.tables.scan.startup.mode = latest-offset
--       Start from NEW orders only. The comparison is about the outage run, and replaying old history would mix in
--       old minutes and their own lateness.
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-sales-window
-- set: sql.tables.scan.idle-timeout = 10 s
-- set: sql.tables.scan.startup.mode = latest-offset
INSERT INTO `sales_per_store_minute_window`
SELECT store_id, window_start, COUNT(DISTINCT order_id)   -- DISTINCT: one order's status events all fall in one window
-- TUMBLE(...) is a windowing table function: it adds window_start and window_end to every row, placing each order in
-- the 1-minute window that contains its created_at. Grouping by the window makes each minute one result, emitted when
-- the watermark passes window_end.
FROM TUMBLE(TABLE `orders`, DESCRIPTOR(created_at), INTERVAL '1' MINUTES)
GROUP BY store_id, window_start, window_end;
