# Measurements (Act 2: Confluent)

Only numbers measured in this build go here, and only numbers from here go into the deck (see the epic README's honesty rule). Each one says when and how it was measured.

## Environment

| What | Value | Measured | How |
|---|---|---|---|
| Trial credit amount | _tbd_ | | UI: top-right menu (☰) > **Billing & payment** > **Payment details & contacts**, the promotional credits section |
| Trial credit expiry | _tbd_ | | Same place: the expiry date next to the credit |
| Standard cluster, base rate | **$0.75 per eCKU-hour**, 1 eCKU minimum (about $18 a day, about $540 for 30 days, idle or not) | 2026-12-15 | `make confluent-cost` (Billing API). The billed line was the first cluster (GCP `lkc-zm9y5o0`, line `KAFKA_NUM_CKUS`). Re-check once the AWS cluster `lkc-pg35mw2` appears, because the API lags by up to a day. |
| Amount paid so far | $0.00: every charge was offset by `PROMO_CREDIT` | 2026-12-15 | `make confluent-cost` |

Rates beyond the base price (throughput, storage, Flink CFU-minutes, connector tasks) appear in `make confluent-cost` as soon as they're used. Add them here when they first show up.

## Latency and correctness

### Story 3: `orders.raw` to `orders` (Flink)

| What | Value | Measured | How |
|---|---|---|---|
| `orders.raw` to `orders`, **read_uncommitted** consumer | **0.03–0.09 s** | 2026-12-15 | One simulator order, with two consumers' local receive times compared. |
| `orders.raw` to `orders`, read_committed consumer | about **31 s** (waits for Flink's transaction commit) | 2026-12-15 | Same test, default isolation. |
| With event-time `ROW_NUMBER` dedup (rejected design) | about **129 s** | 2026-12-15 | Dedup waits for the sparse `orders.raw` watermark. |
| Bad document to `orders.dlq` | arrived with its reason; the pipeline kept running | 2026-12-15 | `order::10492::dlqtest::1`, no `createdAt`. |

### Story 2: Capella to `orders.raw` (managed Couchbase source connector)

| What | Value | Measured | How |
|---|---|---|---|
| Capella write to `orders.raw` (simulator, store 20873) | **0.24–1.53 s** over 32 events; most about 1.1–1.3 s | 2026-12-15 | `make confluent-tail` shows the Kafka timestamp minus the document's `updatedAt`. `updatedAt` seems to record whole seconds, so expect up to about 1 s of error. |
| Events per document change | **1** for Register orders, **2** for simulator (SDK) writes | 2026-12-15 | The SDK writes are imported by App Services, which touches xattrs and causes a second identical change. Story 3 deduplicates. |
| Catch-up after a 33 s connector pause | both paused orders arrived about 4 s after the resume, with no loss or gap | 2026-12-15 | Paused and resumed through the Connect API, with the counter documents checked for continuity (4 → 5 → 6). |
| **Outage backlog** (2 orders taken during an App Endpoint pause) | Reached `orders.raw` **6 ms** after Edge Server pushed them on reconnect. `createdAt` kept (10–12 min before arrival). Only the final state (COMPLETED) arrived. | 2026-12-15 | Edge Server log ("pushed 2 docs in store.pos.orders" at 02:55:21.314) vs the Kafka timestamp 02:55:21.320. |
| Edge Server reconnect delay after a resume | up to **300 s** (retry backoff); immediate with `make online` | 2026-12-15 | Edge Server log: retries at 128 s, 256 s, then 300 s while Capella answered 503. |
| Connector creation time | 3 min 10 s | 2026-12-15 | `make confluent-up` (Terraform `confluent_connector`). |
| **Register Submit to `orders.raw`** (store 10492, through Edge Server, App Services, Capella and the connector) | **median 173 ms, worst 210 ms** (140, 173, 210 ms over 3 orders) | 2026-12-15 | The Kafka record timestamp minus the millisecond submit time in the document ID (`…T023712753Z…`). Compares the laptop's clock with Confluent's, so allow for small clock skew. |

### Story 6: `orders` to the Iceberg table (Tableflow) and the finance query

| What | Value | Measured | How |
|---|---|---|---|
| **Order to queryable in the Iceberg table** | **median 229 s** (221, 229, 241 s) | 2026-12-15 | One simulator order written to Capella, then DuckDB polled `orders` for its `order_id` every 15 s (±15 s). Includes about 1 s from Capella to `orders`. |
| Finance query (`make finance`, DuckDB through the Tableflow REST catalog) | **2.3–3.6 s** | 2026-12-15 | 5 runs, each a fresh DuckDB connection: catalog login, Iceberg metadata, then the query. |
| Iceberg result vs Flink | identical: 10492 5 orders $26.13, 20873 9 orders $71.94 | 2026-12-15 | The same one-row-per-order rule as a Flink snapshot query on `orders`. |

### Story 7: HQ bridge

| What | Value | Measured | How |
|---|---|---|---|
| `orders.raw` to the bridge's SSE stream | **median 1.2 s**, range 0.10–4.7 s (9 orders) | 2026-12-15 | SSE receive time minus the `orders` record's Kafka timestamp. A plain read_uncommitted consumer on `orders` showed the same spread, so the bridge adds hundredths of a second; the spread is Flink's output timing. |
| Bridge restart to a full snapshot | about **3 s**, identical state | 2026-12-15 | Stop, start, compare `/hq/snapshot` field by field. |


### Stories 4 and 5: outage runs (2026-12-16)

Store 10492's link to Capella cut with `make offline`, orders placed on its Register, then `make online`. Store 20873's simulator kept sending (an order every ~6 s). All times UTC.

| What | Value | Measured | How |
|---|---|---|---|
| QUIET detection, after the 2-minute threshold (x) | **0 s**: `detected_at` = last arrival + 2 min exactly (06:48:23.891 → 06:50:23.891) | 2026-12-16 | `store_alerts` vs `store_activity`. On screen it also waits for Flink's watermark (5 s) and 20873's next order (~6 s). |
| BACK detection | at the backlog's arrival: **06:52:44.275**, the same instant the 2 orders reached Kafka | 2026-12-16 | `store_alerts` vs `store_activity` |
| Backlog count | **2 of 2** and **3 of 3** (two runs), equal to SQL++ on Capella | 2026-12-16 | `backlog_orders` vs a Capella count of orders made in the gap |
| Backlog arrival after reconnect | both orders in **one batch** with one Kafka timestamp (06:52:44.275), 61 s and 55 s after they were made | 2026-12-16 | `store_activity` |
| Per-minute counts, Flink vs Capella | **identical** for 10492 (4 minutes) and 20873 (13 minutes) | 2026-12-16 | `sales_per_store_minute` vs SQL++ `COUNT(*)` grouped by `SUBSTR(createdAt,0,16)` |
| Design (b) window, outage orders dropped | **2 of 2** (watermark 5 s); design (a) kept both | 2026-12-16 | `sales_per_store_minute_window` vs `sales_per_store_minute`, minute 06:51 |
| Finance query, outage window | listed **2 of 2** outage orders | 2026-12-16 | `scripts/finance_query.py --outage 06:48:23Z,06:52:44Z --store 10492` |

Still to measure, on a 10+ minute run with orders spread across it: arrival lag of several minutes, time for the counts to settle, and the slide 20 CSV.
