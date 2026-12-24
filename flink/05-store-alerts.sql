-- =====================================================================================================================
-- 05-store-alerts.sql : Story 5, "store gone quiet" and "store back" alerts
-- =====================================================================================================================
--
-- WHAT THIS FILE DOES
--   Raises two kinds of alert per store, into the topic `store_alerts`:
--     QUIET  "store 10492's sync heartbeat hasn't reached head office for 30 seconds" (its sync link is down)
--     BACK   "store 10492 is syncing again after a 4-minute gap, and 7 orders made during the gap caught up"
--   The Head Office screen turns the store's tile red on QUIET and back to blue on BACK (story 8, via the HQ bridge).
--
-- WHERE IT SITS
--
--   orders.raw --> [THIS FILE: store_activity --> QUIET + BACK] --> store_alerts --> HQ bridge --> Head Office
--   It reads orders.raw directly, not `orders`, so it doesn't wait for 03-orders.sql. An alert is about the store's
--   SYNC LINK, so it's decided from sync heartbeats, not orders (changed 2026-12-19):
--     heartbeat::10492  written to Edge Server, reaches Capella only through Edge Server -> App Services
--     heartbeat::20873  written through the App Endpoint's REST API, reaches Capella only through App Services
--     heartbeat::clock  written straight to Capella, bypassing App Services: Flink's clock, see below
--   scripts/store_heartbeat.py rewrites all three every 5 s (`make hq` starts it), and the Couchbase source connector
--   carries every rewrite into orders.raw. Pause the App Endpoint and BOTH stores go QUIET; `make offline` (Edge
--   Server's link only) takes down 10492 alone. Orders no longer decide anything: store 20873's simulator writes
--   straight to Capella, so its orders kept it "live" through an App Services outage, and a store with no customers
--   looked "down" when its link was fine.
--
-- THE HARD PART: DETECTING SOMETHING THAT DIDN'T HAPPEN
--   Flink reacts to data arriving, and a store that has gone quiet sends nothing. Nothing arrives to trigger
--   "nothing arrived". What CAN move Flink forward is time, as measured by OTHER data: the watermark. So:
--     1. Every heartbeat is copied into `store_activity`, stamped with its ARRIVAL time (when it reached Kafka),
--        and the watermark runs on arrival time.
--     2. `store_activity` has ONE partition. Flink's watermark is the minimum across partitions, so with one
--        partition, the clock heartbeat moves the clock forward for EVERY store, including the dark ones. The clock
--        bypasses App Services, so it keeps ticking when App Services is down and both stores are silent.
--        (With 6 partitions, a dark store's partition would hold the watermark still, and no alert would fire.)
--     3. QUIET = a SESSION window per store, gap 30 seconds, on arrival time. A session stays open while heartbeats
--        keep arriving (every 5 s). When 30 seconds pass with nothing from that store (according to the watermark),
--        the session closes and the job emits QUIET. On screen: about 31-36 s after the link is cut (the 30 s gap,
--        the 1 s watermark slack, and the next clock tick, at most 5 s away).
--   Why ARRIVAL time here, when story 4 insists on event time? Story 4 asks "when were orders made". This file asks
--   "is the store's link up right now". Only arrival time answers that: outage orders have old created_at values,
--   but they arrive late.
--
-- BACK AND THE BACKLOG
--   BACK = the first heartbeat from a store more than 30 seconds after its previous one. LAG() looks one row back in
--   that store's arrivals. The job then joins to the store's order events in orders.raw to count the orders made
--   inside the gap that arrived with the reconnect: those are the outage orders, the "backlog". The backlog keeps arriving after the first
--   BACK row, so the count UPDATES as more land. That's why `store_alerts` is an upsert table: each record replaces
--   the previous value for the same alert.
--
-- WATCH-OUTS (known and accepted for the demo)
--   * QUIET needs the clock heartbeat to keep arriving, or the watermark stops. If Capella or the connector is down,
--     nothing arrives at all and no alert fires: head office would need a check outside the pipeline for that.
--   * 30 seconds = 6 missed heartbeats, tuned for a live demo. A real chain would use a few minutes, so a slow
--     network or a heartbeat process restart isn't an incident.
--   * A heartbeat proves the sync path is up, not that the store is selling. "No sales" is a separate question.
--   * Live only: `store_activity` starts reading orders.raw at the LATEST offset. After changing what goes into it,
--     drop it (`make flink-sql SQL="DROP TABLE store_activity"`) before `make flink-up`, so old rows don't replay. A replay of history arrives
--     interleaved across orders.raw's 6 partitions, so rows fall behind the 1 s watermark and are dropped as late,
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
-- TABLE `store_activity`: one row per heartbeat, as it ARRIVED (store_id = the heartbeat's source: 10492, 20873, clock). It's an internal helper topic: nothing outside this
-- file reads it. It exists to give the QUIET and BACK queries a single-partition stream with an arrival-time
-- watermark, which orders.raw (6 partitions) can't give them.
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-store-activity-table
CREATE TABLE IF NOT EXISTS `store_activity` (
  `store_id`   STRING,
  `order_id`   STRING,               -- always NULL now (heartbeats aren't orders); kept so the table's schema holds
  `created_at` TIMESTAMP_LTZ(3),     -- = arrived_at for a heartbeat; QUIET's last_order_at is "last heard from"
  `arrived_at` TIMESTAMP_LTZ(3),     -- when the event reached Kafka (orders.raw's record time): drives the alerts
  -- the clock for this table is ARRIVAL time (Kafka's record time on ONE partition, so near-ordered): 1 s of slack
  WATERMARK FOR `arrived_at` AS `arrived_at` - INTERVAL '1' SECOND
)
DISTRIBUTED INTO 1 BUCKETS            -- ONE partition: any store's traffic advances the watermark for all stores
WITH (
  'changelog.mode'       = 'append',
  'value.format'         = 'avro-registry',
  'kafka.retention.time' = '1 d',     -- only needed for the current day's alerts
  -- QUIET/BACK read this table WITHOUT waiting for Flink's ~30 s transaction commit (changed 2026-12-21: the store
  -- cards flipped 20-60 s after the orders showed). A duplicate or aborted heartbeat lands in the same 1 s bucket
  -- and the same session, so it can't create, hide or repeat an alert.
  'kafka.consumer.isolation-level' = 'read-uncommitted'
);

-- CREATE TABLE IF NOT EXISTS won't change an existing table, and brewpos-flink may not ALTER it ("Permission denied to
-- ALTER on Kafka topic"). To change this definition: make flink-down FILE=05-store-alerts, then
-- make flink-sql SQL="DROP TABLE store_activity", then make flink-up FILE=05-store-alerts. Nothing is lost: it only
-- holds today's live heartbeats.


-- ---------------------------------------------------------------------------------------------------------------------
-- TABLE `store_alerts`: what head office acts on. One row per alert, keyed (store_id, kind, last_order_at): a store's
-- QUIET and BACK for the same outage share last_order_at but differ in kind. Upsert, because a BACK's
-- backlog_orders keeps growing while the backlog lands.
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-store-alerts-table
CREATE TABLE IF NOT EXISTS `store_alerts` (
  `store_id`       STRING NOT NULL,
  `kind`           STRING NOT NULL,            -- QUIET or BACK
  `last_order_at`  TIMESTAMP_LTZ(3) NOT NULL,  -- when the store's last heartbeat arrived before it went quiet
  `detected_at`    TIMESTAMP_LTZ(3),           -- QUIET: last heartbeat + 30 s (when the session closed)
                                               -- BACK: the arrival time of the first order after the gap
  `gap_minutes`    DOUBLE,                     -- BACK only: how long no heartbeat arrived from the store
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
--   1. fill store_activity with the heartbeats from orders.raw (live)
--   2. QUIET from store_activity
--   3. BACK from store_activity
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-store-alerts
EXECUTE STATEMENT SET
BEGIN

-- INSERT 1: copy each heartbeat from orders.raw into store_activity, with its arrival time.
-- The OPTIONS hint applies to this read only: start at the LATEST offset (live events only, see the watch-outs).
INSERT INTO `store_activity`
SELECT
  JSON_VALUE(CAST(`val` AS STRING), '$.source'),                         -- 10492, 20873 or clock
  CAST(NULL AS STRING),
  `$rowtime`,
  `$rowtime`                                                             -- the Kafka record time: ARRIVAL at Confluent
FROM `orders.raw` /*+ OPTIONS('scan.startup.mode' = 'latest-offset') */
WHERE `val` IS NOT NULL                                                  -- skip deletes and expiries
  AND JSON_VALUE(CAST(`val` AS STRING), '$.type') = 'heartbeat'         -- heartbeats only: not orders, counters, _sync
  AND JSON_VALUE(CAST(`val` AS STRING), '$.source') IS NOT NULL;

-- INSERT 2, QUIET: one SESSION window per store over arrival time, closing after 30 seconds with no heartbeat.
-- When it closes: last_order_at = the last heartbeat's arrival, detected_at = window_end (last heartbeat + 30 s).
-- gap_minutes and backlog_orders are NULL: they only apply to BACK. The clock is a source, not a store: no alerts.
INSERT INTO `store_alerts`
SELECT store_id, 'QUIET', MAX(created_at), window_end, CAST(NULL AS DOUBLE), CAST(NULL AS BIGINT)
FROM SESSION(TABLE `store_activity` PARTITION BY store_id, DESCRIPTOR(arrived_at), INTERVAL '30' SECOND)
GROUP BY store_id, window_start, window_end
HAVING store_id <> 'clock';

-- INSERT 3, BACK: find the first heartbeat after a gap, then count the backlog of orders.
INSERT INTO `store_alerts`
SELECT b.store_id, 'BACK', b.last_order_at, b.back_at,
       TIMESTAMPDIFF(SECOND, b.prev_arrived_at, b.back_at) / 60.0,      -- the gap, in minutes
       COUNT(DISTINCT a.order_id)                                       -- the backlog: distinct orders made in the gap
FROM (
  -- b = the "back" moments: heartbeats that came more than 30 seconds after the store's previous one
  SELECT store_id, last_order_at, prev_arrived_at, back_at
  FROM (
    -- For every arrival second, look one arrival second back for the same store (LAG):
    --   prev_arrived_at = when the store's previous heartbeat arrived (the start of any gap)
    --   last_order_at   = the last heartbeat by then (it identifies the outage, matching QUIET's key)
    SELECT store_id, first_arrival AS back_at,
           LAG(last_arrival) OVER (PARTITION BY store_id ORDER BY window_time) AS prev_arrived_at,
           LAG(last_made)    OVER (PARTITION BY store_id ORDER BY window_time) AS last_order_at
    -- Arrivals grouped into 1-second buckets per store first. Rows that share one arrival time are a tie for LAG,
    -- and LAG over a tie returns another row of the tie instead of the arrival before the gap, hiding it. Ties are
    -- normal: a doc often arrives twice with the same timestamp, and a backlog flushed on reconnect lands as one
    -- batch with ONE timestamp (found 2026-12-16: a 2 h gap and a 10 min outage both produced no BACK).
    -- One row per store per second has no ties, and 1 s is small against a 30-second threshold.
    FROM (
      SELECT store_id, window_time,
             MIN(arrived_at) AS first_arrival, MAX(arrived_at) AS last_arrival, MAX(created_at) AS last_made
      FROM TABLE(TUMBLE(TABLE `store_activity`, DESCRIPTOR(arrived_at), INTERVAL '1' SECOND))
      GROUP BY store_id, window_start, window_end, window_time
    )
    WHERE store_id <> 'clock'
  )
  WHERE prev_arrived_at IS NOT NULL AND back_at > prev_arrived_at + INTERVAL '30' SECOND  -- a gap longer than 30 s
) b
-- a = the store's orders MADE during the gap (created after its last heartbeat before the gap, no later than the moment
-- it came back) that ARRIVED with the reconnect (from 5 s before the first heartbeat back: Edge Server flushes orders
-- and the heartbeat in one batch, in any order). Those were taken offline. An order that reached Kafka during the gap
-- (20873's simulator writes straight to Capella) wasn't held, so it isn't backlog. LEFT JOIN: a gap with no orders is
-- still BACK, with backlog 0.
LEFT JOIN (
  SELECT JSON_VALUE(CAST(`val` AS STRING), '$.storeId') AS store_id,
         JSON_VALUE(CAST(`val` AS STRING), '$.orderId') AS order_id,
         CAST(TO_TIMESTAMP(JSON_VALUE(CAST(`val` AS STRING), '$.createdAt'), 'yyyy-MM-dd''T''HH:mm:ss''Z''')
              AS TIMESTAMP_LTZ(3)) AS created_at,
         `$rowtime` AS arrived_at
  FROM `orders.raw` /*+ OPTIONS('scan.startup.mode' = 'latest-offset') */
  WHERE `val` IS NOT NULL AND JSON_VALUE(CAST(`val` AS STRING), '$.type') = 'order'
) a
  ON a.store_id = b.store_id AND a.created_at > b.prev_arrived_at AND a.created_at <= b.back_at
  AND a.arrived_at >= b.back_at - INTERVAL '5' SECOND
  -- and it was HELD: it arrived more than 10 s after it was made. A live order reaches Kafka within ~2 s, so this
  -- leaves out a store's first order after the link returns (made a second before its heartbeat), which made a
  -- store with no Edge Server (20873) show "1 order caught up" when it couldn't sell offline. (changed 2026-12-21)
  AND a.arrived_at > a.created_at + INTERVAL '10' SECOND
GROUP BY b.store_id, b.last_order_at, b.prev_arrived_at, b.back_at;

END;
