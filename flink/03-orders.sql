-- =====================================================================================================================
-- 03-orders.sql : Story 3, "shape the order event"
-- =====================================================================================================================
--
-- WHAT THIS FILE DOES
--   Turns the raw Capella documents in `orders.raw` into a clean, typed ORDER EVENT in `orders`, which every later
--   step reads (sales per minute, store alerts, Tableflow, the HQ bridge). Anything that looks like an order but
--   can't be parsed goes to a dead-letter topic, `orders.dlq`, with the reason, instead of stopping the pipeline.
--
-- WHERE IT SITS
--
--   Capella (brew.pos.orders) --> Couchbase source connector --> orders.raw --> [THIS FILE] --> orders      (good)
--                                                                                           \-> orders.dlq  (bad)
--
-- WHY A SEPARATE "SHAPED" TOPIC AT ALL
--   `orders.raw` is the database's internal document, exactly as Capella stores it: JSON text, camelCase fields,
--   timestamps as strings, nested items, plus documents that aren't orders. If every team parsed that themselves,
--   every team would break when the document changes. So this file does the parsing ONCE, publishes a small typed
--   contract (`orders`, registered in Schema Registry), and every consumer reads that contract instead.
--
-- WHAT orders.raw HOLDS (found in story 2, docs/stories/confluent/02-capture-orders-from-capella.md)
--   order::...                     the order documents: what we want
--   counter::<store>::<date>       per-store order-number counters (the value is a bare number)  -> skipped
--   _sync:local:... _sync:rev:...  Edge Server checkpoints and App Services revision copies      -> skipped
--   null values                    deletes and expiries (e.g. a _sync:rev document expiring)     -> skipped
--   every change twice             for documents written straight to Capella (the simulator): App Services' import
--                                  touches xattrs and Capella emits a second, identical change   -> passed through
--   The connector writes each record as raw bytes with no schema, so Confluent Flink sees the topic as two binary
--   columns: `key` (the document ID, as a JSON string with quotes) and `val` (the document, as JSON text).
--
-- DESIGN DECISIONS, AND WHY
--   1. One event per order CHANGE, not one per order. Each status change (PAID, IN_PREPARATION, READY, COMPLETED)
--      is an update to the same document, so each becomes an event, with `status` saying which. Head office can then
--      follow an order through the store. Consequence: anyone COUNTING orders must take one row per order_id.
--   2. Counting uses the FIRST event per order, never "status = PAID". After an outage only an order's FINAL state
--      reaches Capella (Edge Server replicates the latest revision), so an outage order may never have a PAID event.
--   3. NO deduplication here, on purpose. Confluent's Flink has no processing time (PROCTIME is unsupported), and an
--      event-time ROW_NUMBER dedup holds each record until the watermark passes it: measured 2026-12-15 at ~129 s
--      from orders.raw to orders, because orders.raw is sparse per partition. The pipeline is at-least-once anyway
--      (the connector documents it), so the CONSUMERS are idempotent instead: story 4 takes one row per order_id,
--      story 6 does the same in SQL, and the HQ bridge drops repeated (order_id, status, updated_at).
--   4. Key = store_id. All of a store's events land on the same partition, so they stay in order per store.
--   5. Event time = created_at, the moment the customer ordered, not when the record reached Kafka. That's what lets
--      an order taken during an outage be counted in the minute it was made (story 4).
--
-- HOW TO RUN
--   make flink-up FILE=03-orders      creates the two tables (if missing), then (re)starts the job
--   make flink-down FILE=03-orders    stops and deletes the job; the tables and their topics stay
--   WATCH-OUT: re-applying restarts the job, which reads orders.raw again from the start and appends everything to
--   `orders` a second time. Consumers tolerate duplicates, but for a clean topic drop it first:
--     make flink-sql SQL="DROP TABLE \`orders\`"   (needs ResourceOwner on the orders-key/-value subjects: it has it)
--
-- Times are UTC: scripts/flink.py sets sql.local-time-zone = UTC for every statement.
-- =====================================================================================================================


-- ---------------------------------------------------------------------------------------------------------------------
-- TABLE `orders`: the shaped order event. Creating a Flink table also creates its Kafka topic and registers its Avro
-- schemas (subjects orders-key and orders-value). IF NOT EXISTS makes re-applying the file safe.
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-orders-table
CREATE TABLE IF NOT EXISTS `orders` (
  `store_id`   STRING,              -- which store, e.g. 10492. Also the Kafka key (see DISTRIBUTED BY below)
  `order_id`   STRING,              -- the order's business ID, e.g. ORD-10492-... (the same across all its events)
  `doc_id`     STRING,              -- the Capella document ID, kept so anyone can trace an event back to its source
  `status`     STRING,              -- which change this event is: PAID, IN_PREPARATION, READY, COMPLETED, ...
  `created_at` TIMESTAMP_LTZ(3),    -- EVENT TIME: when the order was made (the document's createdAt)
  `updated_at` TIMESTAMP_LTZ(3),    -- when this particular change happened (the document's updatedAt)
  `total`      DECIMAL(10, 2),      -- order total in dollars. DECIMAL, not DOUBLE, so money sums exactly
  `item_count` INT,                 -- number of line items: a cheap sanity figure, with no need to ship the items
  `channel`    STRING,              -- where it was ordered: POS_REGISTER_1, MOBILE_APP, ...
  -- The watermark tells Flink how far event time has got: "no event older than (newest created_at - 5 s) should
  -- still arrive". Only time-based operators use it, such as the tumbling window in 04b. The updating count in 04
  -- deliberately doesn't depend on it, which is why it never drops late outage orders.
  WATERMARK FOR `created_at` AS `created_at` - INTERVAL '5' SECOND
)
-- 6 partitions, keyed by hash(store_id): each store's events stay in order on one partition, and the key is store_id
DISTRIBUTED BY HASH(`store_id`) INTO 6 BUCKETS
WITH (
  'changelog.mode'       = 'append',         -- every record is a new fact, never an update of an earlier one
  'key.format'           = 'avro-registry',  -- key and value are Avro, with their schemas in Schema Registry. The
  'value.format'         = 'avro-registry',  -- registry rejects incompatible changes (BACKWARD), tested in story 3
  'value.fields-include' = 'all',            -- store_id is in the value too, so consumers needn't decode the key
  'kafka.retention.time' = '7 d'             -- a week of history: enough for any team to start late or replay
);


-- ---------------------------------------------------------------------------------------------------------------------
-- TABLE `orders.dlq`: the dead-letter topic. Order-like documents that can't be shaped land here with a human-readable
-- reason and the raw JSON, so nothing is silently lost and the job keeps running. Nothing reads it automatically:
-- it's for a person to inspect (make confluent-tail TOPIC=orders.dlq FROM=beginning).
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-orders-dlq-table
CREATE TABLE IF NOT EXISTS `orders.dlq` (
  `doc_id`     STRING,              -- the Capella document ID that failed
  `reason`     STRING,              -- why, e.g. "missing or unparseable createdAt: null"
  `raw_value`  STRING,              -- the document exactly as it arrived, to debug or replay by hand
  `arrived_at` TIMESTAMP_LTZ(3)     -- when it reached orders.raw
)
WITH (
  'changelog.mode'       = 'append',
  'value.format'         = 'avro-registry',  -- no key: nobody needs these partitioned or in order
  'kafka.retention.time' = '7 d'
);


-- ---------------------------------------------------------------------------------------------------------------------
-- THE JOB `brewpos-orders-shape`: two INSERTs run as ONE long-running Flink job (EXECUTE STATEMENT SET), so orders.raw
-- is read once and each record goes to exactly one place: `orders` if it's a good order, `orders.dlq` if it's an
-- order-like document that fails, and nowhere if it's bookkeeping (counters, _sync documents, deletes).
-- ---------------------------------------------------------------------------------------------------------------------
-- name: brewpos-orders-shape
EXECUTE STATEMENT SET
BEGIN

-- INSERT 1, the good path: parse each order document into the typed columns above.
-- The column list is named explicitly, so a column added to `orders` later (story 3's schema test) stays NULL
-- instead of breaking this INSERT.
INSERT INTO `orders` (store_id, order_id, doc_id, status, created_at, updated_at, total, item_count, channel)
SELECT store_id, order_id, doc_id, status, created_at, updated_at, total, item_count, channel
FROM (
  SELECT
    -- the key arrives as a JSON string, quotes included ("order::10492::..."), so strip the quotes
    TRIM(BOTH '"' FROM CAST(`key` AS STRING))                                     AS doc_id,
    -- `val` is bytes: CAST(... AS STRING) gives the JSON text, and JSON_VALUE pulls out one field as a string
    JSON_VALUE(CAST(`val` AS STRING), '$.storeId')                                AS store_id,
    JSON_VALUE(CAST(`val` AS STRING), '$.orderId')                                AS order_id,
    JSON_VALUE(CAST(`val` AS STRING), '$.orderStatus')                            AS status,
    -- createdAt looks like 2026-12-16T02:37:12Z (whole seconds, UTC). TO_TIMESTAMP parses it with that exact
    -- pattern (quoted 'T' and 'Z'), in the session time zone, which is UTC. The cast to TIMESTAMP_LTZ makes it an
    -- absolute instant. A value that doesn't match the pattern becomes NULL, and is caught by the WHERE below.
    CAST(TO_TIMESTAMP(JSON_VALUE(CAST(`val` AS STRING), '$.createdAt'),
                      'yyyy-MM-dd''T''HH:mm:ss''Z''') AS TIMESTAMP_LTZ(3))         AS created_at,
    CAST(TO_TIMESTAMP(JSON_VALUE(CAST(`val` AS STRING), '$.updatedAt'),
                      'yyyy-MM-dd''T''HH:mm:ss''Z''') AS TIMESTAMP_LTZ(3))         AS updated_at,
    -- total is a JSON number: read it as DOUBLE, then fix it to 2 decimal places
    CAST(JSON_VALUE(CAST(`val` AS STRING), '$.total' RETURNING DOUBLE) AS DECIMAL(10, 2)) AS total,
    -- items is a JSON array: JSON_QUERY returns it as an ARRAY, and CARDINALITY counts its elements
    CARDINALITY(JSON_QUERY(CAST(`val` AS STRING), '$.items' RETURNING ARRAY<STRING>))    AS item_count,
    JSON_VALUE(CAST(`val` AS STRING), '$.channelOrigin')                          AS channel
  FROM `orders.raw`
  WHERE `val` IS NOT NULL                                     -- skip deletes and expiries (no document body)
    AND JSON_VALUE(CAST(`val` AS STRING), '$.type') = 'order' -- only order documents: counters and _sync docs fail
)
-- An order is only useful with a store, an ID and an event time. Without them it goes to the DLQ (INSERT 2) instead.
WHERE store_id IS NOT NULL AND order_id IS NOT NULL AND created_at IS NOT NULL;

-- INSERT 2, the bad path: everything that is NOT a good order, NOT bookkeeping and NOT a delete, with the first
-- reason it fails. The NOT (...) at the end is the exact opposite of INSERT 1's filters, so every record goes to
-- exactly one of the two topics, or is skipped on purpose.
INSERT INTO `orders.dlq`
SELECT doc_id,
  -- the reasons are checked in order, so the reason is the first thing that's wrong
  CASE
    WHEN JSON_VALUE(raw_json, '$.type') IS NULL           THEN 'not an order document (no type)'
    WHEN JSON_VALUE(raw_json, '$.type') <> 'order'        THEN 'unexpected type: ' || JSON_VALUE(raw_json, '$.type')
    WHEN JSON_VALUE(raw_json, '$.storeId') IS NULL        THEN 'missing storeId'
    WHEN JSON_VALUE(raw_json, '$.orderId') IS NULL        THEN 'missing orderId'
    ELSE 'missing or unparseable createdAt: ' || COALESCE(JSON_VALUE(raw_json, '$.createdAt'), 'null')
  END AS reason,
  raw_json AS raw_value,
  arrived_at
FROM (
  -- `raw` is a reserved word in Flink SQL, hence raw_json. $rowtime is the Kafka record's timestamp: when the
  -- connector wrote it to orders.raw.
  SELECT TRIM(BOTH '"' FROM CAST(`key` AS STRING)) AS doc_id, CAST(`val` AS STRING) AS raw_json, `$rowtime` AS arrived_at
  FROM `orders.raw`
  WHERE `val` IS NOT NULL                        -- deletes and expiries: skipped, not errors
)
WHERE POSITION('_sync:' IN doc_id) <> 1          -- ID starts with _sync: App Services / Edge Server bookkeeping, skipped
  AND POSITION('counter::' IN doc_id) <> 1       -- ID starts with counter:: order-number counters, skipped
  AND POSITION('heartbeat::' IN doc_id) <> 1     -- ID starts with heartbeat:: sync heartbeats for 05-store-alerts, skipped
  AND NOT (                                      -- and it is NOT a good order (the same test as INSERT 1)
    JSON_VALUE(raw_json, '$.type') = 'order'
    AND JSON_VALUE(raw_json, '$.storeId') IS NOT NULL
    AND JSON_VALUE(raw_json, '$.orderId') IS NOT NULL
    AND TO_TIMESTAMP(JSON_VALUE(raw_json, '$.createdAt'), 'yyyy-MM-dd''T''HH:mm:ss''Z''') IS NOT NULL
  );

END;
