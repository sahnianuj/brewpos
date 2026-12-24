# Story 5: Store gone quiet alerts

**Status:** Done (2026-12-16)
**Depends on:** [3 - Shape the order event](03-shape-the-order-event.md)
**Deck:** slide 21, moment 2 ("Flink raises 'store 10492 has gone quiet'"); slide 18 ("store gone quiet → store_alerts")

## Why
Store operations should know a store is dark before the manager calls. The hard part: **Flink only reacts when data arrives, and a quiet store sends nothing.** The detection has to be driven by something that is still moving.

## Scope
1. **Spike (time-box: 1 day):** try the designs in order, and keep the first one that passes the acceptance criteria.
   - **(a) Session window per store:** `SESSION(created_at, INTERVAL 'N' MINUTE)` grouped by `store_id`. A session closes when the store has had no orders for N minutes **and** the watermark moves past the gap. Store 20873's background traffic moves the watermark.
     - Emit `QUIET` with the time of the last order.
     - **Watch out:** the alert fires only when the watermark passes, so if all stores go quiet, nothing fires. Check how idle partitions affect this in Confluent's Flink (idle timeout setting) and record the result.
   - **(b) Heartbeat clock:** a tiny producer (`scripts/hq_clock.py`) writes a tick every 30 seconds to `clock`. Flink joins each store's last-seen time against the latest tick and emits `QUIET` when the gap is over N minutes. This works even if every store is quiet, at the cost of an extra moving part.
   - **(c) Fallback:** the detection runs in the HQ bridge (story 7), which tracks the last-seen time per store and writes to `store_alerts` itself. It's simple and reliable, but it isn't Flink. Only use it if (a) and (b) both fail, and say so in the deck notes.
2. **BACK event:** when a quiet store's next order arrives, emit `BACK` with the outage length and the number of backlog orders. Count these by `created_at` falling inside the gap.
3. `store_alerts` schema: `store_id`, `kind` (`QUIET` or `BACK`), `last_order_at`, `detected_at`, `gap_minutes`, `backlog_orders` (only on BACK).
4. N (the quiet threshold) comes from the demo pace. Store 10492 in a demo gets orders every 30–60 seconds, so **N = 2 minutes** for the demo. Note in the deck that a real store uses a threshold that depends on the time of day.
5. Store the SQL in `flink/05-store-alerts.sql`.

## Acceptance criteria
- [x] Pause the App Endpoint while orders are being placed on the 10492 Register. `QUIET` for 10492 appears within N + [x] minutes. Record x. **x = 0**: `detected_at` is exactly 2 min after the last arrival (06:48:23.891 → 06:50:23.891 UTC), every time. The run cut Edge Server's link with `make offline` rather than pausing the App Endpoint; the effect on 10492 is the same.
  - Store 10492's orders must go through Edge Server, so a paused endpoint actually stops them. `simulate_traffic.py` writes straight to Capella and bypasses the pause, so use it only for store 20873.
- [x] Store 20873 never alerts while its traffic continues (no 20873 alert from 06:13 to 06:57 UTC, with an order every ~6 s).
- [x] After resuming, `BACK` for 10492 appears with the right backlog count, checked against the orders placed during the outage. Two runs: backlog **2** (06:51:43, 06:51:49) and backlog **3** (06:40:50, 06:40:58, 06:41:04), both equal to a SQL++ count on Capella.
- [x] No duplicate QUIET events for one outage (one QUIET per gap in all four gaps seen).
- [x] Record the chosen design and the measured detection delay in `measurements.md`.

**Two BACK bugs found and fixed on 2026-12-16** ([flink/05-store-alerts.sql](../../../flink/05-store-alerts.sql)). BACK used `LAG(arrived_at)` over single arrivals, and LAG over rows with the *same* timestamp returns another row of the tie, not the arrival before the gap. Ties are normal: (1) each simulator order arrives twice with one timestamp, which hid a 132-minute gap for 20873; (2) Edge Server flushes an outage backlog as one batch with one timestamp, which hid every real outage. The fix groups arrivals into 1-second buckets per store before LAG. After the fix, the job recomputed the missed BACK alerts from `store_activity`.

## Note for the demo script
In Act 1 the store link is cut by pausing the **App Endpoint**, so Edge Server stops syncing to Capella. To head office, that's exactly a store going dark: no more 10492 orders reach Capella or Kafka. Store 20873 has no Edge Server and writes through the same App Endpoint, so it stops selling (see the 2026-12-20 change below).

## Change on 2026-12-19: heartbeats decide LIVE / QUIET, with a 30-second gap
Orders were the wrong signal for "is the store's sync link up". Store 20873's simulator writes straight to Capella, so pausing the App Endpoint never took it down, and a store with no customers looked dark when its link was fine. Now:
- `scripts/store_heartbeat.py` (started by `make hq`) rewrites `heartbeat::10492` through Edge Server, `heartbeat::20873` through the App Endpoint's REST API, and `heartbeat::clock` straight to Capella, every 5 s. All three land in `orders.raw` through the connector.
- `store_activity` now holds heartbeats only, and the session gap is **30 s** (was 2 min). Pausing the App Endpoint takes **both** stores QUIET; `make offline` takes only 10492.
- `heartbeat::clock` is design **(b)** from the spike, carried in `orders.raw` instead of a separate topic: it bypasses App Services, so the watermark keeps moving when both stores are silent.
- BACK's backlog now counts orders made in the gap **that arrived with the reconnect**, read from `orders.raw`.
- The heartbeat branch in the `pos.orders` sync function gives heartbeats no channel, so no device pulls them; they also carry no `storeId`, so no store query matches them.
- The measurements above were taken with the 2-minute order-based design and need re-running.

## Change on 2026-12-20: store 20873's orders go through the App Endpoint too
Its heartbeat went through App Services but its orders didn't, so with the App Endpoint paused the 20873 tile read QUIET while its sales kept ticking. Now `make hq` runs `simulate_traffic.py --via-app-services`: every write (the order, its status events, the stock decrements) is a PUT to the App Endpoint's REST API as `APP_SERVICES_USERNAME`, with client-generated order ids like the Edge Server app's (`ORD-20873-<timestamp>-<suffix>`). While the App Endpoint is paused, 20873 can't take orders. They're logged as not taken and are not queued, because it has no Edge Server. On Resume its BACK shows 0 orders caught up, which is the contrast with 10492. Needs `APP_SERVICES_USERNAME` to have the `store-20873` channel on `orders`, `order_status_events` and `stock_levels` (`scripts/assign_app_service_channels.py`); a 401/403 stops the simulator with that hint instead of passing for an outage.
