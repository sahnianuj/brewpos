# Story 4: Sales per store per minute (event time)

**Status:** Done (2026-12-16)
**Depends on:** [3 - Shape the order event](03-shape-the-order-event.md)
**Deck:** slide 20 (the event-time chart: this story makes it real), slide 21 (the head office query)

## Why
This is the moment that shows streaming understanding: after an outage, the orders must count in the minute they were **made**, not the minute they **arrived**. The deck's chart is illustrative today; this story replaces it with a measured run.

## Input facts from stories 2 and 3 (2026-12-15)
- **Count `COUNT(DISTINCT order_id)`, never PAID events.** After an outage only an order's final state arrives (for example, COMPLETED only), and simulator writes arrive twice. Revenue should come from one row per order, for example a first `GROUP BY store_id, order_id`.
- `orders` is append-only and keyed by `store_id`. Store 10492 is on partition 1 and 20873 on partition 2, so 4 of the 6 partitions are idle: watermark-based windows will lag. That's more evidence for design (a).
- Apply SQL with `make flink-up FILE=04-…`, and check with `make flink-sql`.

## Scope
1. Build `sales_per_store_minute` (`store_id`, `minute`, `orders`, `revenue`), counted from `orders` where the status is PAID, using event time (`created_at`).
2. **Compare two designs on a real outage, and keep the one that's right:**
   - **(a) Updating aggregate:** `GROUP BY store_id, minute bucket of created_at`. The result is an updating table (upsert by key). Late orders update their minute; nothing is dropped. Output to a topic with upsert semantics (a compacted changelog). **Expected winner.**
   - **(b) Tumbling window** (`TUMBLE` on `created_at`, 1 minute) with a short watermark delay. The results are final, but orders later than the watermark are dropped. Measure how many outage orders it drops with a 30-minute outage. This is the evidence for the slide 20 notes.
3. Also compute arrival-time counts (by `$rowtime`) for the same period. This series is only for the slide 20 "counted when they arrived" chart.
4. Store the SQL in `flink/04-sales-per-minute.sql`.

## Acceptance criteria
- [x] With normal traffic (store 20873 every 5 seconds, plus Register orders in 10492), counts per minute match a SQL++ count on Capella for the same minutes. Check 3 minutes for each store. 2026-12-16: **all equal**: 10492 at 06:40, 06:41, 06:42, 06:51 UTC (2, 1, 1, 2) and 20873 at every minute 06:40–06:52 (11, then 10 a minute).
- [x] **Outage run:** with design (a), each outage minute ends up with the right count. 2026-12-16 (`make offline` / `make online`): 10492's outage minutes 06:40 (2), 06:41 (1) and 06:51 (2) all equal Capella.
- [x] The design (b) result is recorded: how many outage orders the window dropped, and with what watermark delay. 2026-12-16: the 1-minute window on `created_at` (watermark 5 s) dropped **2 of 2** outage orders (10492, minute 06:51; it emitted 20873's 06:51 count and nothing for 10492). Design (a) counted both. Small sample: the window ran for one minute only; repeat on the longer run.
- [x] Export the arrival-time and event-time counts for an outage run to `measurements/outage-run-<date>.csv`: `make outage-csv` wrote `measurements/outage-run-2026-12-16-10492.csv`.

**Panel prep, not part of done:** for the slide 20 chart, re-export after a 10+ minute outage with orders spread across it, so the "when arrived" series shows a visible gap and spike, and note how long the counts took to settle.

## Notes
- Watermarks are per partition, and both stores may share partitions. This is why design (a) is the safe default: it doesn't depend on any store's clock.
- If the updating topic is consumed by the HQ bridge (story 7), the bridge must treat it as an upsert by (`store_id`, `minute`), not as append-only.

**CSV export (2026-12-15):** `make outage-csv` writes the outage run's per-minute counts, by when made and by when arrived, to `measurements/outage-run-<date>-10492.csv` for the slide 20 chart (see story 9).
