-- =====================================================================================================================
-- demo-queries.sql : queries to SHOW during the panel demo. Paste one into the Confluent Cloud Flink SQL workspace.
-- =====================================================================================================================
--
-- Not applied by any make target: `make flink-up` and `make demo-up` only run the files they name (03, 04, 05).
-- Nothing here creates a table or starts a long-running job. Stop each query when you're done with it (the ■ button),
-- so it doesn't keep using the compute pool.
--
-- WHERE TO RUN IT
--   Confluent Cloud > Environments > (the brewpos environment) > Flink > Open SQL workspace.
--   Set the catalog to the environment and the database to the Kafka cluster (the drop-downs at the top).
--
-- DECK: this is the query on the demo slide ("Watching from head office"). Earlier deck drafts showed
--   `SELECT window_start, orders ...`. That column doesn't exist: the table from 04-sales-per-minute.sql has
--   `minute`, `orders` and `revenue`. `minute` is a reserved word in Flink SQL, so it needs backticks.
-- =====================================================================================================================


-- ---------------------------------------------------------------------------------------------------------------------
-- 1. SALES PER MINUTE FOR STORE 10492 (demo moments 2 and 3: the outage minutes fill in)
--
-- Start it BEFORE you cut the link, and leave the result panel open. It's a continuous query on an upsert table, so
-- the panel shows one row per minute and updates rows in place:
--   * During the outage: no new rows for 10492, because its orders haven't reached Kafka yet.
--   * After `make online`: the outage minutes appear, each with the orders made in that minute (event time),
--     even though they all arrived together. That's the "nothing lost, counted in the right minute" moment.
-- Don't add ORDER BY: in a continuous query Flink can only sort on a time attribute, and `minute` isn't one.
-- The result panel lets you sort by column instead.
--
-- Say: "This is the table the Head Office screen reads. Watch the outage minutes fill in when the store reconnects."
-- ---------------------------------------------------------------------------------------------------------------------
SELECT `minute`, orders, revenue
FROM `sales_per_store_minute`
WHERE store_id = '10492';


-- ---------------------------------------------------------------------------------------------------------------------
-- 2. THE ALERTS FOR BOTH STORES (optional, moments 1-2: QUIET, then BACK)
-- Shows QUIET about 30 s after a store's sync heartbeat stops (pause the App Endpoint: both stores), and BACK when it resumes.
-- ---------------------------------------------------------------------------------------------------------------------
SELECT *
FROM `store_alerts`
WHERE store_id IN ('10492', '20873');


-- ---------------------------------------------------------------------------------------------------------------------
-- From a terminal instead (a snapshot: one result, then it stops; ORDER BY works here):
--   make flink-sql SNAPSHOT=1 SQL="SELECT \`minute\`, orders, revenue FROM sales_per_store_minute WHERE store_id = '10492' ORDER BY \`minute\`" ROWS=50
--
-- Finance's query is NOT this one. Finance reads the `orders` Iceberg table through Tableflow with DuckDB:
--   sql/finance_today.sql and sql/finance_outage_orders.sql (make finance).
-- =====================================================================================================================
