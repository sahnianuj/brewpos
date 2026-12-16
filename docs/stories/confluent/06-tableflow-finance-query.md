# Story 6: Tableflow and the finance query

**Status:** Done (2026-12-16)
**Depends on:** [3 - Shape the order event](03-shape-the-order-event.md)
**Deck:** slide 18 ("Tableflow: orders as an Iceberg table"), slide 21 moment 3 ("Finance doesn't wait"), slide 22

## Why
Finance should close the day from data that's already there, with no overnight extract and no ETL pipeline. Tableflow keeps `orders` as an open Iceberg table that any SQL engine can read.

## Scope
1. Enable Tableflow on the `orders` topic, in Iceberg format.
   - **Storage:** try Confluent-managed storage first. If the laptop's query engine can't read from it, use our own S3 bucket (bring your own storage) with a scoped IAM role. Record which one, and why.
2. Choose the query engine, in this order: **DuckDB on the laptop** (Iceberg extension, through Tableflow's Iceberg REST catalog), then Athena or Snowflake if DuckDB can't reach the catalog. Record the decision.
3. Write the finance query `sql/finance_today.sql`:
   ```sql
   -- today's sales per store, counted by when orders were made
   SELECT store_id, COUNT(*) AS orders, SUM(total) AS revenue,
          MIN(created_at) AS first_order, MAX(created_at) AS last_order
   FROM orders
   WHERE status = 'PAID' AND CAST(created_at AS DATE) = CURRENT_DATE
   GROUP BY store_id ORDER BY store_id;
   ```
   Add a variant that lists only the orders made during a given outage window. This is the "outage orders included" proof.
4. Write `scripts/finance_query.py`, which runs the query with DuckDB and prints a table. Story 7 reuses it.
5. Measure the **freshness**: how long after an order appears in `orders` it shows up in the Iceberg table. Tableflow commits on an interval; record the observed delay.

## Progress (2026-12-15)
- **Tableflow is on.** `confluent_tableflow_topic.orders` (Iceberg, **Confluent-managed storage**) is in Terraform. Managed storage works from the laptop, so there's no S3 bucket or IAM role of our own.
- **Enabling it is an admin action.** A service-account Tableflow key got **403**, even with `ResourceOwner` on `orders`. So the topic is enabled with a Tableflow key owned by your user. It was first made by hand; Terraform now creates it (`confluent_api_key.tableflow_admin`), and `make confluent-deploy` enables the topic on a second apply, once Flink has created `orders`. Reading needs much less: `brewpos-flink`'s Tableflow key (`confluent_api_key.tableflow`) is enough.
- **Engine: DuckDB 1.5 on the laptop.** It attaches Tableflow's Iceberg REST catalog (OAuth client credentials) and reads the data files with **vended credentials**, so no storage keys exist anywhere. The catalog endpoint and key come from Terraform state (`terraform output tableflow`), so nothing is added to `.env`. Athena or Snowflake weren't needed.
- **Query:** [sql/finance_today.sql](../../../sql/finance_today.sql), run with `make finance` (or `make finance DAY=2026-12-16`) through [scripts/finance_query.py](../../../scripts/finance_query.py). Story 7 imports `run_query()` from it.
  - The scope's draft (`WHERE status = 'PAID'`, `COUNT(*)`) would be wrong here. `orders` has one event per status change, simulator writes arrive twice, and after an outage only an order's final state arrives (story 2). So the query takes one row per order (`GROUP BY store_id, order_id`, earliest `created_at`), then counts per store for the UTC day. This is the same rule as story 4.
- **Outage-window variant:** [sql/finance_outage_orders.sql](../../../sql/finance_outage_orders.sql), run with `make finance OUTAGE="2026-12-16T02:42,2026-12-16T02:56" STORE=10492`. It lists every order a store made inside the window.
- **Verified:** for each store, `make finance` gives the same counts and revenue as a Flink snapshot of `orders` (10492: 5 orders, $26.13; 20873: 9 orders, $71.94). A DuckDB query takes about 3 s, including the catalog login.
- **Freshness: median 229 s (about 4 minutes)**, measured as 241, 221 and 229 s from writing a simulator order to Capella until DuckDB finds it in the Iceberg table. It was polled every 15 s, so each figure is ±15 s. Capella to `orders` takes about 1 s of that; the rest is Tableflow's commit interval. During the demo, the Head Office tiles (from Flink) can be a few minutes ahead of finance.
- **No credentials in git:** `.env`, `terraform.tfstate`, `.terraform/` and `.tools/` are gitignored. A scan of every tracked and untracked file found none of the 7 secret values in `.env`.

## Acceptance criteria
- [x] The query returns both stores, with counts that match the Flink side. (Compared with a Flink snapshot of `orders` using the same one-row-per-order rule; `sales_per_store_minute` uses that rule too.)
- [x] After an outage run, the outage-window variant lists every order placed during the outage in 10492: both orders of the 2026-12-16 06:48–06:52 UTC run (`finance_query.py --outage ... --store 10492`), matching Capella.
- [x] Freshness is measured and recorded (median of 3): **229 s**. The demo script says "The table catches up within about 4 minutes" ([docs/demo-script-act2.md](../../demo-script-act2.md)).
- [x] No storage credentials are in git. Managed storage with vended credentials means none exist.

## Open questions
- ~~Is Tableflow on the trial and on this cluster type?~~ Yes: Standard cluster, trial, managed storage.
- ~~Does the Iceberg REST catalog work with DuckDB's Iceberg extension from a laptop?~~ Yes, DuckDB 1.5 with vended credentials.
- **IBM angle:** watsonx.data can read Iceberg. Don't build it; mention it in the notes.
