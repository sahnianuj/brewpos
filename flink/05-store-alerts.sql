-- =====================================================================================================================
-- 05-store-alerts.sql : Story 5, "store gone quiet" and "store back" alerts
-- =====================================================================================================================
--
-- WHAT THIS FILE DOES
--   Raises two kinds of alert per store, into the topic `store_alerts`:
--     QUIET  "no orders from store 10492 have reached head office for 2 minutes" (its link is probably down)
--     BACK   "store 10492 is sending again after a 12-minute gap, and 7 orders made during the gap caught up"
--   The Head Office screen turns the store's tile red on QUIET and back to blue on BACK (story 8, via the HQ bridge).
--
-- WHERE IT SITS
--
--   orders.raw --> [THIS FILE: store_activity --> QUIET + BACK] --> store_alerts --> HQ bridge --> Head Office
--   It reads orders.raw directly, not `orders`, so it doesn't wait for 03-orders.sql. An alert is about the store's
--   link, and any order document arriving proves the link is up.
--
-- THE HARD PART: DETECTING SOMETHING THAT DIDN'T HAPPEN
--   Flink reacts to data arriving, and a store that has gone quiet sends nothing. Nothing arrives to trigger
--   "nothing arrived". What CAN move Flink forward is time, as measured by OTHER data: the watermark. So:
--     1. Every order event is copied into `store_activity`, stamped with its ARRIVAL time (when it reached Kafka),
--        and the watermark runs on arrival time.
--     2. `store_activity` has ONE partition. Flink's watermark is the minimum across partitions, so with one
--        partition, store 20873's steady traffic moves the clock forward for EVERY store, including the dark one.
--        (With 6 partitions, the dark store's partition would hold the watermark still, and no alert would fire.)
--     3. QUIET = a SESSION window per store, gap 2 minutes, on arrival time. A session stays open while orders keep
--        arriving less than 2 minutes apart. When 2 minutes pass with nothing from that store (according to the
--        watermark), the session closes and the job emits QUIET.
--   Why ARRIVAL time here, when story 4 insists on event time? Story 4 asks "when were orders made". This file asks
--   "is the store's link up right now". Only arrival time answers that: outage orders have old created_at values,
--   but they arrive late.
--
-- BACK AND THE BACKLOG
--   BACK = the first arrival from a store more than 2 minutes after its previous arrival. LAG() looks one row back in
--   that store's arrivals. The job then joins back to `store_activity` to count the store's orders whose created_at
--   falls inside the gap: those are the outage orders, the "backlog". The backlog keeps arriving after the first
--   BACK row, so the count UPDATES as more land. That's why `store_alerts` is an upsert table: each record replaces
--   the previous value for the same alert.
--
-- WATCH-OUTS (known and accepted for the demo)
--   * QUIET needs SOME store to keep sending, or the watermark stops. In the demo the 20873 simulator does that. A
--     real chain always has some store selling, or use a heartbeat topic.
--   * 2 minutes suits the demo pace (an order every 30-60 s). A real store needs a threshold by time of day:
--     2 quiet minutes at 7:40 am is an incident, 2 quiet minutes at 3 pm isn't.
--   * QUIET also fires in a normal lull longer than 2 minutes. It's a signal for head office to check, not proof.
--   * Live only: `store_activity` starts reading orders.raw at the LATEST offset. A replay of history arrives
--     interleaved across orders.raw's 6 partitions, so rows fall behind the 5 s watermark and are dropped as late,
--     and the gaps come out wrong. Alerts are about now anyway.
--   * The BACK join keeps every arrival in state. Fine for a demo. In production, use an interval join or a state
--     TTL (statement property sql.state-ttl).
--
-- HOW TO RUN
--   make flink-up FILE=05-store-alerts       creates the two tables (if missing), then (re)starts the job
--   make flink-down FILE=05-store-alerts     stops and deletes the job; the tables and topics stay
--   Watch it:  make confluent-tail TOPIC=store_alerts
-- =====================================================================================================================


-- ---------------------------------------------------------------------------------------------------------------------
-- TABLE `store_activity`: one row per order event, as it ARRIVED. It's an internal helper topic: nothing outside this
-- file reads it. It exists to give the QUIET and BACK queries a single-partition stream with an arrival-time
-- watermark, which orders.raw (6 partitions) can't give them.
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-store-activity-table
CREATE TABLE IF NOT EXISTS `store_activity` (
  `store_id`   STRING,
  `order_id`   STRING,
  `created_at` TIMESTAMP_LTZ(3),     -- when the order was made: used to count the backlog for BACK
  `arrived_at` TIMESTAMP_LTZ(3),     -- when the event reached Kafka (orders.raw's record time): drives the alerts
  -- the clock for this table is ARRIVAL time, with 5 s of slack for events arriving slightly out of order
  WATERMARK FOR `arrived_at` AS `arrived_at` - INTERVAL '5' SECOND
)
DISTRIBUTED INTO 1 BUCKETS            -- ONE partition: any store's traffic advances the watermark for all stores
WITH (
  'changelog.mode'       = 'append',
  'value.format'         = 'avro-registry',
  'kafka.retention.time' = '1 d'      -- only needed for the current day's alerts
);


-- ---------------------------------------------------------------------------------------------------------------------
-- TABLE `store_alerts`: what head office acts on. One row per alert, keyed (store_id, kind, last_order_at): a store's
-- QUIET and BACK for the same outage share last_order_at but differ in kind. Upsert, because a BACK's
-- backlog_orders keeps growing while the backlog lands.
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-store-alerts-table
CREATE TABLE IF NOT EXISTS `store_alerts` (
  `store_id`       STRING NOT NULL,
  `kind`           STRING NOT NULL,            -- QUIET or BACK
  `last_order_at`  TIMESTAMP_LTZ(3) NOT NULL,  -- created_at of the store's last order before it went quiet
  `detected_at`    TIMESTAMP_LTZ(3),           -- QUIET: last arrival + 2 min (when the session closed)
                                               -- BACK: the arrival time of the first order after the gap
  `gap_minutes`    DOUBLE,                     -- BACK only: how long nothing arrived from the store
  `backlog_orders` BIGINT,                     -- BACK only: orders made during the gap, arriving with the backlog
  PRIMARY KEY (`store_id`, `kind`, `last_order_at`) NOT ENFORCED
)
WITH (
  'changelog.mode'       = 'upsert',
  'key.format'           = 'avro-registry',
  'value.format'         = 'avro-registry',
  'value.fields-include' = 'all',              -- every field in the value, so the HQ bridge needn't decode the key
  'kafka.retention.time' = '7 d'
);


-- ---------------------------------------------------------------------------------------------------------------------
-- THE JOB `brewpos-store-alerts`: three INSERTs run as ONE Flink job (EXECUTE STATEMENT SET):
--   1. fill store_activity from orders.raw (live)
--   2. QUIET from store_activity
--   3. BACK from store_activity
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-store-alerts
EXECUTE STATEMENT SET
BEGIN

-- INSERT 1: copy each order event from orders.raw into store_activity, with its arrival time.
-- The OPTIONS hint applies to this read only: start at the LATEST offset (live events only, see the watch-outs).
INSERT INTO `store_activity`
SELECT
  JSON_VALUE(CAST(`val` AS STRING), '$.storeId'),
  JSON_VALUE(CAST(`val` AS STRING), '$.orderId'),
  CAST(TO_TIMESTAMP(JSON_VALUE(CAST(`val` AS STRING), '$.createdAt'), 'yyyy-MM-dd''T''HH:mm:ss''Z''') AS TIMESTAMP_LTZ(3)),
  `$rowtime`                                                             -- the Kafka record time: ARRIVAL at Confluent
FROM `orders.raw` /*+ OPTIONS('scan.startup.mode' = 'latest-offset') */
WHERE `val` IS NOT NULL                                                  -- skip deletes and expiries
  AND JSON_VALUE(CAST(`val` AS STRING), '$.type') = 'order'             -- order documents only, not counters or _sync
  AND JSON_VALUE(CAST(`val` AS STRING), '$.storeId') IS NOT NULL;

-- INSERT 2, QUIET: one SESSION window per store over arrival time, closing after 2 minutes with no arrivals.
-- When it closes: last_order_at = the newest order made in the session, detected_at = window_end (last arrival + 2 min).
-- gap_minutes and backlog_orders are NULL: they only apply to BACK.
INSERT INTO `store_alerts`
SELECT store_id, 'QUIET', MAX(created_at), window_end, CAST(NULL AS DOUBLE), CAST(NULL AS BIGINT)
FROM SESSION(TABLE `store_activity` PARTITION BY store_id, DESCRIPTOR(arrived_at), INTERVAL '2' MINUTES)
GROUP BY store_id, window_start, window_end;

-- INSERT 3, BACK: find the first arrival after a gap, then count the backlog.
INSERT INTO `store_alerts`
SELECT b.store_id, 'BACK', b.last_order_at, b.back_at,
       TIMESTAMPDIFF(SECOND, b.prev_arrived_at, b.back_at) / 60.0,      -- the gap, in minutes
       COUNT(DISTINCT a.order_id)                                       -- the backlog: distinct orders made in the gap
FROM (
  -- b = the "back" moments: arrivals that came more than 2 minutes after the store's previous arrival
  SELECT store_id, last_order_at, prev_arrived_at, back_at
  FROM (
    -- For every arrival second, look one arrival second back for the same store (LAG):
    --   prev_arrived_at = when the store's previous order arrived (the start of any gap)
    --   last_order_at   = the newest order made by then (it identifies the outage, matching QUIET's key)
    SELECT store_id, first_arrival AS back_at,
           LAG(last_arrival) OVER (PARTITION BY store_id ORDER BY window_time) AS prev_arrived_at,
           LAG(last_made)    OVER (PARTITION BY store_id ORDER BY window_time) AS last_order_at
    -- Arrivals grouped into 1-second buckets per store first. Rows that share one arrival time are a tie for LAG,
    -- and LAG over a tie returns another row of the tie instead of the arrival before the gap, hiding it. Ties are
    -- normal: each order often arrives twice with the same timestamp, and a backlog flushed on reconnect lands as
    -- one batch with ONE timestamp (found 2026-12-16: a 2 h gap and a 10 min outage both produced no BACK).
    -- One row per store per second has no ties, and 1 s is nothing against a 2-minute threshold.
    FROM (
      SELECT store_id, window_time,
             MIN(arrived_at) AS first_arrival, MAX(arrived_at) AS last_arrival, MAX(created_at) AS last_made
      FROM TABLE(TUMBLE(TABLE `store_activity`, DESCRIPTOR(arrived_at), INTERVAL '1' SECOND))
      GROUP BY store_id, window_start, window_end, window_time
    )
  )
  WHERE prev_arrived_at IS NOT NULL AND back_at > prev_arrived_at + INTERVAL '2' MINUTE   -- a gap longer than 2 min
) b
-- a = the store's orders MADE during the gap: created after its last arrival before the gap, and no later than the
-- moment it came back. Those orders were taken offline and are arriving now, with the backlog.
JOIN `store_activity` a
  ON a.store_id = b.store_id AND a.created_at > b.prev_arrived_at AND a.created_at <= b.back_at
GROUP BY b.store_id, b.last_order_at, b.prev_arrived_at, b.back_at;

END;
