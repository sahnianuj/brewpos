# Story 7: HQ bridge service

**Status:** Done (2026-12-16)
**Depends on:** stories [4](04-sales-per-store-per-minute.md), [5](05-store-gone-quiet-alerts.md), [6](06-tableflow-finance-query.md)
**Deck:** slide 21 (what the Head Office screen shows)

## Input facts from story 3 (2026-12-15)
- Consume with **`isolation.level=read_uncommitted`**: committed reads lag about 31 s behind Flink's transaction commits, while uncommitted reads take about 0.05 s.
- **Drop repeated `(order_id, status, updated_at)`**: `orders` is at-least-once, and simulator writes arrive twice.
- `orders` values are Avro (Schema Registry). `store_id` is in the value as well as the key.

## Why
The Head Office view (story 8) needs live data from Kafka. Browsers can't speak the Kafka protocol, and API keys must stay on a server. A small bridge consumes the topics and streams them to the browser over SSE, the same way the store screens get Edge Server's changes feed.

## Scope
`hq/` (Python 3.11+, FastAPI, `confluent-kafka` with Schema Registry Avro deserialisation, `duckdb`):

| Endpoint | What it serves |
|---|---|
| `GET /hq/stream` | SSE. Typed events, one stream: `order` (from `orders`; PAID events only, with `created_at` and the Kafka arrival time), `sales` (upserts from `sales_per_store_minute`), `alert` (from `store_alerts`), `health` (every 5 s: consumer lag per topic, events per minute) |
| `GET /hq/snapshot` | The current state for a page load: per-store status (LIVE or QUIET, last order time), the last 50 orders, the last 60 minutes of sales per store, open alerts |
| `POST /hq/finance/query` | Runs `sql/finance_today.sql` (or the outage-window variant) through DuckDB; returns the rows and how long it took |
| `GET /hq/health` | Liveness, and whether each topic consumer is assigned |

Behaviour:
- **One consumer group `hq-bridge`**, starting from today's beginning, so the page shows today's state, not only new events. State is in memory and rebuilt on restart.
- **Sales is an upsert** keyed by (`store_id`, `minute`). The bridge keeps the latest value, never a sum (see story 4).
- **Store status** comes from alerts: QUIET sets the store to quiet, BACK sets it to live. It doesn't use guesswork from order gaps, unless story 5 chose design (c).
- **Arrival lag per order** (arrival time minus `created_at`) is sent with each order event. The Head Office view uses it to show "made 7:42, arrived 8:11" for outage orders. This makes event time visible.
- **CORS** is open to the webapp's dev origin only. The bridge runs on `:8600`.
- A `make hq` target starts it, reading the credentials from `.env`.

## What was built (2026-12-15)
[hq/bridge.py](../../../hq/bridge.py), started with `make hq` (uvicorn on `:8600`). It reads `.env` for the HQ key and Schema Registry, and decodes Avro values through Schema Registry (`confluent-kafka[avro,schemaregistry]`).

| Decision | Choice | Why |
|---|---|---|
| Which order events to stream | **Every distinct `(order_id, status, updated_at)`**, not PAID only. Each event is flagged `first_seen` the first time its order appears. | After an outage only an order's final state arrives (story 2), so a PAID-only stream would hide exactly the outage orders. Repeats (simulator duplicates, replays) are dropped. |
| Starting point | **Partitions assigned directly**, starting at today's first offset (`offsets_for_times`, midnight UTC). No group join, and no offsets committed. | State is in memory, so it's rebuilt from today on every start. Joining a group made a restart wait about 45 s for the old member's session to expire. A direct assignment starts at once. Group `hq-bridge` is still the client's group id, inside its ACL. |
| Arrival time | The **first** `orders` record's Kafka timestamp for each order (`first_arrived_at`). `lag_seconds` = that − `created_at`. | Shows "made 7:42, arrived 8:11" for outage orders. That timestamp is when Flink wrote the record, within seconds of the change reaching `orders.raw` for live traffic. **Rebuilding the Flink tables restamps history** with the rebuild time, so don't rebuild between the outage and the demo. |
| Store status | The latest alert per store by `detected_at`: QUIET → `QUIET`, BACK → `LIVE`. A store with no alerts is `LIVE`. | Story 5's design (a). There's no guessing from gaps in orders. |
| Sales | Kept per `(store_id, minute)`, latest value wins; tombstones delete. The snapshot returns the last 60 minutes. | Upsert topic (story 4). |
| Snapshot for story 8 | Also returns all of today's sales rows (the store tiles' totals) and `arrivals`: orders per store per minute of first arrival (the "when arrived" chart). | The page needs both without another endpoint. |
| `health` | Every 5 s: consumer lag per topic, orders per minute (by Kafka arrival), and partitions assigned. | |
| Finance | `POST /hq/finance/query` with `{"query":"today","day":...}` or `{"query":"outage","store":...,"start":...,"end":...}`. It calls story 6's `run_query()`. | One copy of the SQL. |
| CORS | `http://localhost:5173` and `http://127.0.0.1:5173` (Vite's dev server) only. Any other origin gets 400. | |

## Measured (2026-12-15)
- **Stream latency:** order events reach `curl -N /hq/stream` a median **1.2 s** after the change landed in `orders.raw` (9 orders, range 0.10–4.7 s). A plain consumer on `orders` sees the same spread, so the bridge adds only hundredths of a second. The spread is Flink's output timing.
- **Finance endpoint:** 2.5–3.6 s per query (3 runs of `today`, plus the outage variant). Most of that is the Tableflow catalog login and Iceberg metadata, since each query opens a fresh DuckDB connection to see the latest snapshot.
- **Restart:** stop and start rebuilds an identical snapshot: the same 15 orders field for field, the same sales rows (no double counting), and the same store states. It's ready in about 3 s.
- **No secrets to the browser:** none of the 17 credential values in `.env` appear in `/hq/snapshot` or `/hq/health`. The responses carry topic data only.

## Acceptance criteria
- [x] `curl -N localhost:8600/hq/stream` shows order events within **1.2 s (median; 4.7 s worst of 9)** of `orders.raw`.
- [x] Killing and restarting the bridge rebuilds the same snapshot, with no double-counted sales.
- [x] Through an outage run, the stream shows QUIET, then BACK, and the backlog orders arrive with lag values matching the outage length. 2026-12-16: QUIET 06:50:23, BACK 06:52:44 (gap 4.3 min, backlog 2); the two backlog orders arrived 61 s and 55 s after they were made, which is when they were made inside the outage. (They were placed in its last minute, so a longer lag is for the story 8 run.)
- [x] The finance endpoint returns within **about 3 s** (2.5–3.6 s).
- [x] No Confluent or storage secret is ever sent to the browser. `/hq/snapshot` and `/hq/health` were checked here; the page source is checked in story 8.

## Out of scope
Authentication for the bridge (local demo only; say so if asked). Multi-user state.
