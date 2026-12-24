# Demo script: Act 2 (Confluent): head office sees every sale

Act 2 follows straight on from Act 1's outage. It's **one link cut, seen from both sides**: the store keeps selling (Act 1), and head office knows the store has gone quiet, sees every outage order arrive, and can close the day (Act 2). Deck: slide 21 (these three moments), slide 22 (the numbers), slide 20 (the chart).

Every number said aloud comes from [measurements.md](stories/confluent/measurements.md).

## Screen layout

| Where | What |
|---|---|
| Main screen, left half | Act 1 store windows: Register, Espresso Bar, Label Station and Pickup, as a 2 × 2 grid of tabs |
| Main screen, right half | **Head Office** tab (`hq` role, bridge `http://localhost:8600`), 1440 × 900 or full height |
| Second desktop | Confluent Cloud: the `orders` topic's message viewer, the Flink workspace (statements list), and Schema Registry. Capella: the App Endpoint page with **Pause** / **Resume** |

Each browser tab keeps its own role (sessionStorage). Open a **new** tab for each role; a duplicated tab copies the role.

## Before the panel

| When | Do |
|---|---|
| Evening before | `make demo-up` if Act 2 was torn down. Time it (story 9). |
| 1 hour before | Start: `make dev` (Edge Server + web app), `make hq` (bridge, store 20873's traffic, heartbeats). Then run `make demo-preflight` until it says **READY**. |
| 1 hour before | Capella awake? Laptop IP in Capella's allowlist (new network)? Recording open in a tab. Phone hotspot ready. |
| 5 minutes before | `make demo-preflight` once more. Head Office shows both stores **LIVE**, `hq/heartbeat.log` shows no `DOWN` line, and the finance panel's "Run query" works. |

`make hq` also starts the **sync heartbeats** (`scripts/store_heartbeat.py`), and they must keep running for the whole demo. LIVE / QUIET comes from them, not from orders: every 5 s each store's heartbeat doc goes through its own sync path (10492: Edge Server → App Services; 20873: the App Endpoint's REST API) into Capella and on to `orders.raw`. A third "clock" heartbeat goes straight to Capella, so Flink's clock keeps moving even when both stores are silent (story 5).

## Moment 1: the sync link goes down (Act 1's link cut, seen from head office)

**Do:** in Act 1, pause the App Endpoint in Capella and keep taking Register orders in store 10492 (at least 3 over the next couple of minutes).

**Show:** about **35 s** after the pause, **both** Head Office tiles turn **⚠ QUIET** and the alerts appear: "10492 QUIET · no sync since 07:59:12" and the same for 20873. The tile counts up the seconds since. 20873's **sales stop** too: it has no Edge Server, and its register writes every order through the App Endpoint, so while it's paused 20873 can't take orders (`hq/traffic.log` shows `DOWN ... orders not taken`). (`make offline` instead cuts only Edge Server's link: then only 10492 goes QUIET, and 20873 keeps selling.)

**Say:**
- *Business leader:* "Head office knows within half a minute that its stores have lost their sync link: not tomorrow, when someone reads a report. Market St keeps serving customers on its own, as you just saw. The other store has no Edge Server: it's stopped selling."
- *Technology leader:* "Every store's sync path carries a heartbeat into the same change stream as the orders. Flink SQL on Confluent Cloud runs a session window per store over it: no heartbeat for 30 seconds closes the window and raises the alert. No custom service, no polling the stores."

## Moment 2: the link comes back, and every order counts in the minute it was made

**Do:** resume the App Endpoint in Capella. Nothing else: Capella takes 1½–2 minutes to bring it back, and the moment it answers, the heartbeat writer restarts Edge Server's replication (`KICK` in `hq/heartbeat.log`), so 10492 doesn't sit out Edge Server's retry backoff (up to 5 minutes). If 10492 stays QUIET while 20873 is LIVE, run `make online`, which does the same restart by hand.

**Show:**
1. Within seconds of each store's link returning, its tile goes back to **● LIVE** (both within about 10 s of the App Endpoint answering; the card flips 2–6 s after the store's orders show), and the alert reads "BACK · off [x] min · [k] orders caught up" (20873: **0 orders**: with no Edge Server it couldn't sell during the outage, so there's nothing to catch up. 10492 brings back every order it took offline: that's the difference Edge Server makes).
2. **Live orders:** the outage orders appear with "⟲ arrived [x] min late (outage)".
3. **Sales per minute (store 10492):** flip the toggle.
   - **When arrived:** a gap during the outage, then a spike when the store reconnects. This is what a naive dashboard shows.
   - **When made:** steady bars, with the outage orders back in the minutes they were made. The outage is shaded.
4. **The Flink query behind it** (it's on the deck's demo slide): in the Confluent Cloud Flink SQL workspace, the query was started *before* the link cut, and the outage minutes now fill in:
   ```sql
   SELECT `minute`, orders, revenue
   FROM `sales_per_store_minute`
   WHERE store_id = '10492';
   ```
   Paste-ready, with notes and the alerts query: [flink/demo-queries.sql](../flink/demo-queries.sql). Stop it (■) after the demo.

**Say:**
- *Business leader:* "Nothing was lost, and nothing is double-counted. The orders taken during the outage are counted in the minute the customer paid, not when the cable was fixed."
- *Technology leader:* "Event time, not arrival time. An updating aggregate in Flink corrects the earlier minutes when the late orders arrive, instead of a window that has already closed and drops them. This is slide 20, live."

## Moment 3: finance doesn't wait

**Do:** in the Finance panel, click **Run query**, then **Outage orders**.

**Show:** today's orders and revenue per store, read with SQL from the `orders` **Iceberg table**, then the list of orders 10492 took during the outage. The footer shows "Iceberg table via Tableflow · query [~3] s".

**Say:**
- *Business leader:* "Finance closes the day from the same data. No overnight extract, no reconciliation of paper orders."
- *Technology leader:* "Tableflow keeps the topic as an open Iceberg table. Any engine reads it: here it's DuckDB on this laptop. The table catches up within about **4 minutes** (measured: 229 s median), so a query right after the reconnect may be one commit behind the tiles. Ask again a few minutes later and it's all there."

If the outage orders aren't in the Iceberg table yet when you click, say exactly that, carry on, and click again before the close of Act 2.

## If something goes wrong

| Symptom | Recovery |
|---|---|
| Head Office says "bridge disconnected" | Restart `make hq`. It rebuilds the same state from today in about 3 s, and the page reconnects on its own. |
| No QUIET alert | Check the heartbeats are running (`pgrep -f store_heartbeat`, `hq/heartbeat.log`): the clock heartbeat moves Flink's clock. `make hq` restarts them. |
| A tile goes QUIET without a link cut | `hq/heartbeat.log` shows which path is `DOWN` (Edge Server stopped? Laptop IP not in the App Endpoint's allowlist?). |
| Outage orders don't arrive after Resume | Run `make online` (Edge Server backoff). |
| Anything else | Play the recording (fallback), from the tab opened before the panel. |

## Afterwards

- `make outage-csv` writes `measurements/outage-run-<date>-10492.csv` (made vs arrived per minute) for the slide 20 chart.
- `make demo-down` stops everything that bills except the cluster. Then delete the cluster in the UI if the demo is over (see [infra/confluent/README.md](../infra/confluent/README.md#teardown)).
