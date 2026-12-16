# Story 3: Shape the order event

**Status:** Done (2026-12-15)
**Depends on:** [2 - Capture orders from Capella](02-capture-orders-from-capella.md)
**Deck:** slide 19 (all three columns), slide 18 ("Flink SQL: parse, type, key by store" and "orders: schema-checked event")

## Why
Teams should read a clean, versioned order event, not the database's internal document. This story turns `orders.raw` into `orders`: typed, keyed by store, with event time, registered in Schema Registry, and with bad records sent to `orders.dlq` instead of stopping the pipeline.

## What was built (2026-12-15)

- **SQL:** [flink/03-orders.sql](../../../flink/03-orders.sql), applied with `make flink-up FILE=03-orders`.
  - It creates the `orders` table: Avro key and value, key `store_id`, 6 buckets, watermark `created_at - 5 s`, 7-day retention.
  - It creates the `orders.dlq` table.
  - It starts **one running statement**, `brewpos-orders-shape`: a statement set holding both INSERTs, which halves the compute it would use as two statements.
- **Runner:** [scripts/flink.py](../../../scripts/flink.py). `make flink-up` / `flink-down FILE=…`, `make flink-sql SQL="…"` for one-off queries, and `make flink-status`. Statements run as `brewpos-flink` in `brewpos-pool`, using a Flink API key created by Terraform and read from its state (nothing extra in `.env`).
- **Ignored, not sent to the DLQ:** `_sync:` documents, `counter::` documents and null values (deletes and expiries).
- **To the DLQ:** anything else that isn't a parseable order, with a `reason`.

## Decisions (2026-12-15)

| Decision | Why |
|---|---|
| **Grain:** one event per order change, with `status` | Keeps the full history. After an outage, only the final state arrives, so counts use the first event per `order_id`. |
| **No deduplication in Flink.** Duplicate changes from SDK writes pass through, and consumers are idempotent. | Confluent's Flink has no processing time (`PROCTIME` is unsupported). An event-time `ROW_NUMBER` dedup held each record until `orders.raw`'s watermark passed it: **measured at about 129 s**, because `orders.raw` is sparse per partition. The connector is at-least-once anyway. Story 4 counts `DISTINCT order_id`, story 6 uses DISTINCT, and the HQ bridge drops repeated `(order_id, status, updated_at)`. |
| **Live consumers read `read_uncommitted`.** Finance reads committed. | Flink writes exactly-once, in transactions committed about every 30 s. A `read_committed` consumer saw new events about 31 s late, and a `read_uncommitted` one about 0.03–0.09 s after `orders.raw`. The HQ bridge (story 7) uses `read_uncommitted`: an aborted transaction could show a record twice, which it already tolerates. Tableflow (story 6) stays committed, so finance numbers are exact. |
| **INSERT names its target columns** | So a column added later stays NULL and doesn't break the statement. |
| **`brewpos-flink` is `ResourceOwner` on its own output subjects** | `DROP TABLE` deletes the topic **and** its schemas. With only DeveloperWrite, and then DeveloperManage, Schema Registry refused the delete (40301), so the drop failed and each redeploy replayed `orders.raw` into the old topic (3× the events). To rebuild cleanly: `make flink-down FILE=03-orders`, then `DROP TABLE` both tables, then `make flink-up`. |

## Input facts from story 2 (2026-12-15)
- The `orders.raw` value is the raw order JSON. The key is the document ID, for example `order::20873::20261216::1`, not `store_id`, so re-keying is needed.
- **Simulator (SDK) writes arrive twice** with an identical body; Register orders through Edge Server arrive once. Deduplicate, for example on `(orderId, orderStatus, updatedAt)`.
- **`counter::<store>::<date>` documents also arrive**, with a bare number as their value. Drop them; don't send them to the DLQ.
- **`_sync:local:checkpoint/…` (Edge Server checkpoints) and `_sync:rev:…` (App Services revision copies, empty values) also arrive.** They're filtered here, by `type = 'order'`, not in the connector, to keep scope small (decided 2026-12-15). `orders.raw` stays a complete raw copy.
- **After an outage, only the final state arrives** (for example, just COMPLETED). Count **the first event per `orderId`**, whatever its status, never PAID only. This overrides the default in scope item 1.
- Statuses seen: PAID, IN_PREPARATION (repeated, once per item started), READY, COMPLETED.

## Scope
1. **Decide the grain** from story 2's finding about how many events one order produces:
   - **(a) One event per order change** (PAID, READY, COMPLETED, each an event). This keeps the full history; counts must then use only the first event per order.
   - **(b) One event per order**, taken when it's first PAID. This makes counting simple.
   - Default: **(a) into `orders`, plus a `status` field.** Stories 4 and 6 count PAID events only. Record the decision here.
2. In Flink SQL, create the `orders` table: Avro value with the schema in Schema Registry, key `store_id`, distributed by `store_id`. The fields are on slide 19:
   - `store_id STRING` (key), `order_id STRING`, `status STRING`
   - `created_at TIMESTAMP_LTZ(3)` (event time), `total DECIMAL(10,2)`, `item_count INT`, `channel STRING`
   - Watermark on `created_at`. The delay is decided in story 4, so start with 5 seconds.
3. Write an `INSERT INTO orders SELECT ...` from `orders.raw`:
   - `JSON_VALUE` extraction
   - a filter on `type = 'order'`
   - parse `createdAt`, cast `total`, `CARDINALITY` of the items array (or the equivalent)
4. Route records that fail parsing to `orders.dlq`, along with the raw value and a reason: either a second statement with the inverse filter, or the platform's dead-letter option if one exists for Flink statements. Verify which.
5. Store all the SQL in `flink/03-orders.sql`, with comments, so it can be replayed.
6. **Schema change test:**
   - Add a nullable field `loyalty_id STRING`, and check the new schema version registers as backward compatible.
   - Check that an incompatible change (dropping `store_id`) is rejected.
   - Then revert.

## Acceptance criteria
- [x] Every Register order appears in `orders` with all the fields populated. Checked 2026-12-15: all 5 store 10492 orders (3 normal, 2 from the outage) and store 20873's orders, with `store_id`, `order_id`, `status`, `created_at`, `updated_at`, `total`, `item_count` and `channel` matching the raw documents.
- [x] The key is `store_id`, and both stores' events are on their expected partitions. Store 10492 → partition 1 (42 events) and 20873 → partition 2 (114 events), each store always on the same partition.
- [x] `created_at` equals the order's `createdAt`, not the Kafka timestamp. For an outage order, `created_at` is earlier than the arrival time. The outage orders show `created_at` 02:43:00 and 02:44:22, though they arrived at 02:55:21.
- [x] A hand-crafted bad document (no `createdAt`), written to Capella with the SDK, lands in `orders.dlq`. The pipeline keeps running. `order::10492::dlqtest::1` landed with reason `missing or unparseable createdAt: null`, and `brewpos-orders-shape` stayed RUNNING. The test document was then deleted, and its deletion was ignored.
- [x] Schema evolution is proven with Schema Registry's compatibility check against `orders-value` version 1, which is set to **BACKWARD**:
  - Adding a nullable `loyalty_id` (default null) → **compatible**.
  - Changing `store_id` from string to int → **rejected** (`MISSING_UNION_BRANCH`).
  - Dropping `store_id` → **compatible**. The story expected this to be rejected, but under BACKWARD a new reader just ignores the removed field. For the deck, use the type change as the "rejected" example.
  - **Not registered as version 2:** Confluent's Flink rejects `ALTER TABLE orders ADD (...)` ("Changing physical columns is not supported yet"). The live schema stays at version 1, so there's nothing to revert. Take the deck screenshots from the compatibility check in the Schema Registry UI.

## How to test
- Confluent Cloud UI: the Flink workspace (`SELECT * FROM orders`), and the topic message viewer for `orders` and `orders.dlq`.
- `make flink-sql SQL='SELECT * FROM `orders` LIMIT 20'`, and `make flink-status`

## Cost
- One running Flink statement (`brewpos-orders-shape`) uses the compute pool continuously. See its CFU-minutes the next day with `make confluent-cost`. To stop it: `make flink-down FILE=03-orders`.
