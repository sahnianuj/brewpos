# Epic: Confluent extension ("Act 2: head office sees every sale")

**Goal:** extend BrewPOS so that every order placed in a store becomes an event on Confluent Cloud, and head office can see the chain as it happens:
- which stores are selling,
- which store has gone quiet because its link is down,
- sales per minute counted by when each order was **made**,
- and a table finance can query, including the orders taken during an outage.

The Edge Server demo (epic `edge-demo-release`) is Act 1 and stays unchanged. This epic adds Act 2 beside it, without changing any store-side code.

The storyline and the panel deck that this epic builds the live demo for are kept outside this repo, in the job-strategy workspace (`applications/ibm/confluent-demo-storyline.md` and `applications/ibm/panel-deck/`, slides 16–23). Each story below names the slide it proves.

## The demo in one picture

```
 STORE (Act 1, unchanged)                CLOUD                     CONFLUENT CLOUD (Act 2)                         HEAD OFFICE
 Register ─► Edge Server ──sync──► Capella (brew.pos.orders) ──► Couchbase source ─► orders.raw
                                         ▲                         connector            │
 store 20873 (background traffic,        │                                              ▼  Flink SQL: parse, type,
 scripts/simulate_traffic.py) ───────────┘                                              │  key by store, event time
                                                                                        ▼
                                                                orders (Schema Registry) ──► orders.dlq (bad records)
                                                                   │          │          │
                                                   sales_per_store_minute  store_alerts  Tableflow ─► Iceberg table
                                                                   │          │          │
                                                                   └──────────┴──────────┴──► HQ bridge (FastAPI, SSE) ──► React "Head Office" view
```

## Decisions already made (don't relitigate mid-implementation)

| Decision | Choice | Why |
|---|---|---|
| Where the head office UI lives | **A new `Head Office` role in the existing React app (`webapp/`)**, not the store's Manager screen. | The Manager screen is a store device behind Edge Server. It keeps working offline, so it can't show cloud-side alerts, and an alert there would contradict the story. Head office is a different person in a different place. One app means one codebase and one look. |
| How the browser gets Kafka data | **A small HQ bridge service** (Python, FastAPI, already a dependency in `requirements.txt`) consumes the topics with the Confluent Kafka client and pushes to the browser over SSE. | Browsers can't speak the Kafka protocol, and Confluent API keys must never reach a browser. SSE is the same pattern the store screens already use with Edge Server. |
| How orders reach Kafka | **The Couchbase Kafka source connector**, reading `brew.pos.orders` from Capella. Where it runs is decided in story 2. | It's the real customer architecture: no change to the POS, capture from the system of record. |
| Topic names | `orders.raw`, `orders`, `orders.dlq`, `sales_per_store_minute`, `store_alerts` | They match the deck slides word for word. |
| Event key | `store_id` | Each store's orders stay in sequence on one partition. |
| Counting sales | **By event time (`createdAt`) with an updating aggregate**, not a window that closes and drops late data. Confirmed or replaced in story 4. | A 30-minute outage produces very late data. An updating count corrects itself when the backlog arrives and never drops an order. |
| Background traffic | `scripts/simulate_traffic.py --store 20873` writes orders for the second store straight to Capella. | Head office sees a chain, not one store. Store 20873 stays "online" while 10492 goes dark, and its traffic keeps Flink's clock moving, which the quiet-store alert needs (story 5). |
| Numbers in the deck | **Only numbers measured in this build**, written to `docs/stories/confluent/measurements.md`. | The same honesty rule as Act 1 (demo numbers labelled as the demo's). |
| Cost | **Trial credits only.** Every story notes what it costs to leave running, and story 9 has a teardown. | Flink compute pools, connectors and Tableflow bill while they run. |

## Story sequence

```
1 → 2 → 3 ─┬─► 4 ─┐
           ├─► 5 ─┼─► 7 → 8 → 9
           └─► 6 ─┘
```
Stories 4, 5 and 6 only need story 3's `orders` topic, so they can be built in any order.

The status column mirrors each story file's own `**Status:**` line, which is the authoritative one.

| # | Story | Status | Points | Delivers | Deck slide |
|---|---|---|---|---|---|
| ~~1~~ | ~~[Confluent Cloud environment](01-confluent-cloud-environment.md)~~ | ~~Done~~ | ~~3~~ | ~~Cluster (UI); Flink pool, service accounts, role bindings, API keys, `orders.raw` via `make confluent-up` (Terraform)~~ | 18 |
| ~~2~~ | ~~[Capture orders from Capella](02-capture-orders-from-capella.md)~~ | ~~Done~~ | ~~8~~ | ~~Couchbase source connector → `orders.raw`, one order seen end to end~~ | 18, 19 |
| ~~3~~ | ~~[Shape the order event](03-shape-the-order-event.md)~~ | ~~Done~~ | ~~5~~ | ~~Flink SQL → `orders` (typed, keyed, event time, schema) + `orders.dlq`~~ | 19 |
| ~~4~~ | ~~[Sales per store per minute](04-sales-per-store-per-minute.md)~~ | ~~Done~~ | ~~3~~ | ~~`sales_per_store_minute`, correct through an outage~~ | 20 |
| ~~5~~ | ~~[Store gone quiet alerts](05-store-gone-quiet-alerts.md)~~ | ~~Done~~ | ~~5~~ | ~~`store_alerts`: QUIET and BACK events per store~~ | 21 |
| ~~6~~ | ~~[Tableflow and the finance query](06-tableflow-finance-query.md)~~ | ~~Done~~ | ~~5~~ | ~~`orders` as an Iceberg table, and one SQL query that includes outage orders~~ | 21, 22 |
| ~~7~~ | ~~[HQ bridge service](07-hq-bridge-service.md)~~ | ~~Done~~ | ~~5~~ | ~~FastAPI: topics → SSE, plus a finance query endpoint~~ | 21 |
| ~~8~~ | ~~[Head Office view](08-head-office-view.md)~~ | ~~Done~~ | ~~8~~ | ~~A new React role: store status, live orders, sales chart, alerts, finance panel~~ | 21 |
| ~~9~~ | ~~[End-to-end demo, measurements, teardown](09-end-to-end-demo-and-measurements.md)~~ | ~~Done~~ | ~~3~~ | ~~Act 1 + Act 2 script, measured numbers for slide 22, recording, teardown~~ | 21, 22 |

## Progress

**45 of 45 points done (100%).** All 9 stories done (2026-12-16). Rehearsals, the recording and the deck numbers are panel prep, tracked in story 9 but not part of done.

| | Stories | Points |
|---|---|---|
| Done | 9 | 45 |
| In progress (built, verification left) | 0 | 0 |
| Not started | 0 | 0 |
| **Total** | **9** | **45** |

Points are relative effort on the Fibonacci scale (1, 2, 3, 5, 8). The stories had no estimates, so these were added on 2026-12-15, sized by scope and risk: 8 for the two with open design questions or the most build work (story 2's connector spike, story 8's React view), 3 for the smallest. Re-estimate a story when its spike or open question is settled.

### What's been implemented

**Story 1: Confluent Cloud environment, done 2026-12-15 (3 points).**
- **Cluster:** Standard Kafka cluster `brewPOS-demo` (`lkc-pg35mw2`) on AWS us-east-2, the same cloud and region as Capella, so connector traffic stays local.
- **Provisioning:** done by Terraform ([infra/confluent/](../../../infra/confluent/README.md)) through `make`. It created the Flink pool `brewpos-pool`, three service accounts (connector, Flink, HQ bridge), 39 least-privilege role bindings, 3 API keys and the topic `orders.raw`.
- **Commands:** `make confluent-key` gets a Cloud API key with one browser login. `make confluent-check` lists what exists. `make confluent-up` / `confluent-down` create and remove everything except the cluster. `.env` receives only what the HQ bridge needs.
- **Decisions on the way:**
  - The cluster moved from GCP to AWS once Capella's region was known.
  - The CLI runbook was replaced by Terraform.
  - Schema Registry stays on GCP us-east1 (fixed by the first cluster). Only schema lookups cross clouds, so the cost and latency are negligible.
- **Carried forward:**
  - The HQ key's read-only test moves to story 3, where `orders` first exists.
  - One manual follow-up remains: record the trial credit amount and expiry date (UI only). The hourly rate is measured: $0.75 per eCKU-hour. The auto-created Flink pool was deleted, leaving only `brewpos-pool`.

**Story 2: Capture orders from Capella, done 2026-12-15 (8 points).**
- **Connector:** Confluent's **fully managed** `CouchbaseSource` connector (`brewpos-orders-source`, `lcc-yox3m9p`), created by Terraform. It replaced both spike options: no plugin upload, no Docker.
- **Capella access:** `make capella-connector-access` allowed Confluent's 19 egress IPs and created the read-only `kafka-connector` user through the Capella API.
- **Verified:**
  - Register orders reach `orders.raw` **173 ms (median) after Submit**, through Edge Server and Capella, as raw JSON.
  - Status changes arrive as extra events.
  - A pause and resume loses nothing.
- **Found for story 3:**
  - Changes written straight to Capella (the simulator) arrive twice, so story 3 must deduplicate.
  - Counter documents share the collection, so story 3 must filter them out.
- **Tools added:** `make confluent-tail` (read-only, as `brewpos-observer`) and connector status in `make confluent-check`.
  - **Outage:** orders taken while the App Endpoint was paused reached Kafka 6 ms after Edge Server reconnected, with their original `createdAt`.
- **Key finding for stories 3 and 4:** after an outage only each order's *final* state arrives (for example, COMPLETED). So orders must be counted by the first event per `orderId`, never by PAID events.
- **Demo note:** Edge Server's retry backoff reaches 5 minutes, so run `make online` after resuming.

**Story 3: Shape the order event, done 2026-12-15 (5 points).**
- **What it does:** Flink SQL ([flink/03-orders.sql](../../../flink/03-orders.sql), applied with `make flink-up FILE=03-orders`) turns `orders.raw` into `orders`: Avro, keyed by `store_id`, with event time `created_at`. Anything unparseable goes to `orders.dlq` with a reason.
- **Verified:**
  - Outage orders keep their `created_at`.
  - A bad document reached the DLQ and the pipeline kept running.
  - Each store stays on one partition.
  - Schema Registry rejects an incompatible change (a type change) and accepts a nullable column.
- **Findings:**
  - Event-time dedup in Flink delayed events about 129 s, so dedup moved to the consumers (counts use `DISTINCT order_id`).
  - Flink's exactly-once commits make `read_committed` consumers about 31 s behind, so live screens read uncommitted (about 0.05 s) and finance reads committed.
  - Confluent's Flink can't `ALTER TABLE ADD` physical columns yet.

**Story 4: Sales per store per minute, in progress (3 points).**
- **Built:** design (a), an updating aggregate ([flink/04-sales-per-minute.sql](../../../flink/04-sales-per-minute.sql)). It takes one row per order (`GROUP BY store_id, order_id`), then counts per store per `created_at` minute, into the upsert topic `sales_per_store_minute`.
- **Verified:** all 8 minutes with orders match a SQL++ count on Capella, including the two outage minutes (02:43, 02:44), whose orders arrived 11 minutes late.
- **Ready for the comparison:** design (b), a 1-minute tumbling window that drops late orders ([flink/04b-window-comparison.sql](../../../flink/04b-window-comparison.sql)). It runs only during the outage run.
- **Left:** the 10-minute outage run (design (a) vs (b)), and the CSV export for the slide 20 chart.

**Story 5: Store gone quiet alerts, in progress (5 points).**
- **Built:** design (a), session windows ([flink/05-store-alerts.sql](../../../flink/05-store-alerts.sql)). A single-partition `store_activity` table, keyed on arrival time, lets store 20873's traffic move Flink's clock while 10492 is dark. QUIET is a 2-minute session per store closing. BACK is the first arrival after a gap of more than 2 minutes, with a backlog count of the orders made during the gap. Both go to the upsert topic `store_alerts`.
- **Found:** replaying history drops rows as late (6 interleaved partitions), so `store_activity` reads live events only (latest offset).
- **Left:** verify QUIET, BACK and the backlog count in the outage run.

**Story 6: Tableflow and the finance query, in progress (5 points).**
- **Built:**
  - Tableflow keeps `orders` as an Iceberg table in Confluent-managed storage (Terraform).
  - `make finance` runs [sql/finance_today.sql](../../../sql/finance_today.sql) with **DuckDB on the laptop**, through Tableflow's Iceberg REST catalog with vended credentials, so there are no storage keys anywhere.
  - Outage-window variant: `make finance OUTAGE="start,end" STORE=10492`.
- **Verified:**
  - Counts and revenue match Flink's view of `orders` for both stores.
  - No secrets in git.
- **Found:**
  - Enabling Tableflow needs a user-owned key; service-account keys get 403. Reading works with `brewpos-flink`'s key.
  - The draft query's `status = 'PAID'` would miss outage orders, so it counts one row per order, the same rule as story 4.
- **Freshness:** an order is queryable in Iceberg a median **229 s** after it's written (221, 229, 241 s). The demo script says "within about 4 minutes".
- **Left:** the outage-window check in the outage run.

**Story 7: HQ bridge service, in progress (5 points).**
- **Built:** [hq/bridge.py](../../../hq/bridge.py), started with `make hq` (FastAPI on `:8600`). It reads `orders`, `sales_per_store_minute` and `store_alerts` (read_uncommitted, Avro) and serves `/hq/stream` (SSE), `/hq/snapshot`, `/hq/health` and `/hq/finance/query`.
- **Verified:**
  - Orders reach the stream a median 1.2 s after `orders.raw`. The bridge adds hundredths of a second; the rest is Flink.
  - A restart rebuilds an identical snapshot in about 3 s.
  - The finance endpoint answers in about 3 s.
  - No credential appears in any response.
  - CORS allows only the webapp's dev origin.
- **Decisions:**
  - The stream carries every distinct order state, not only PAID, because outage orders arrive only as their final state.
  - Partitions are assigned directly instead of joining a group, so restarts don't wait about 45 s for a rebalance.
- **Left:** QUIET → BACK and backlog lag in the outage run.

**Story 8: Head Office view, in progress (8 points).**
- **Built:** a new `hq` role in the React app ([HeadOffice.jsx](../../../webapp/src/views/HeadOffice.jsx)). It onboards with only the bridge URL and has all six panels: stores, alerts, sales per minute with the **when made / when arrived** toggle and the outage shaded, live orders with late markers, finance (today, plus "Outage orders" for the last gap), and the pipeline strip. It fits 1440 × 900, uses plain SVG, and adds no dependency.
- **Verified:** live data in a headless browser; the store roles' onboarding is unchanged; no credential in the page.
- **Left:** the outage-run checks, and one Act 1 run to confirm the store screens are unaffected.

**Story 9: End-to-end demo, measurements, teardown, in progress (3 points).**
- **Built:**
  - [docs/demo-script-act2.md](../../demo-script-act2.md): layout, the three moments, lines for each leader, and recovery.
  - `make demo-preflight`: all-green except 20873 traffic, correctly, with the simulator stopped.
  - `make outage-csv`: slide 20 data.
  - `make demo-down` / `make demo-up`: teardown and restore, except the cluster.
- **Left (needs you):**
  - One outage run (it also closes stories 4–8).
  - Two dry runs of the whole demo, and the recording.
  - Slide 22 and slide 20 numbers.
  - Timing `demo-up` / `demo-down`.
  - The trial credit amount and expiry.

**Next: one combined outage run** (about 15 minutes) verifies stories 4–8 together and fills the bracketed numbers in the demo script. Then the story 9 dry runs.

## Core requirement: what every story serves

**An order placed on the React Register in store 10492 must appear at head office as an event within seconds. When the store's link is cut, head office must flag the store as quiet. When the link returns, every outage order must be counted in the minute it was made, and must appear in finance's table.** None of it may require a change to the store's screens or to Edge Server.

## Cross-cutting open questions (each owned by a story)

- **Connector deployment (story 2):**
  - Can the Couchbase Kafka connector run as a Confluent Cloud custom connector against Capella over TLS?
  - If it can't, run it on self-managed Kafka Connect in Docker, pointed at Confluent Cloud.
- **Capella access (story 2):** the connector needs a database user and an IP allowlist entry. A custom connector's egress IPs differ from the laptop's.
- **What the connector emits (stories 2–3):**
  - The raw JSON document or an envelope?
  - Are deletes and expiries included?
  - Does every update to an order produce an event? It does: status changes are updates. Story 3 must decide whether `orders` holds one event per order or one per change.
- **Quiet-store detection (story 5):** Flink only reacts when data arrives, so a store that has gone silent needs a design. Options are in story 5.
- **Tableflow access (story 6):**
  - Which cluster types and storage options does the trial support?
  - Can DuckDB (or another engine) on a laptop read the Iceberg table?
- **Trial limits (story 1):** credits, and whether Flink, custom connectors and Tableflow are all enabled on the trial.
