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
| 1 hour before | Start: `make dev` (Edge Server + web app), `make hq` (bridge), and store 20873's traffic: `.venv/bin/python scripts/simulate_traffic.py --store 20873 --interval 5 --auto-advance`. Then run `make demo-preflight` until it says **READY**. |
| 1 hour before | Capella awake? Laptop IP in Capella's allowlist (new network)? Recording open in a tab. Phone hotspot ready. |
| 5 minutes before | `make demo-preflight` once more. Head Office shows both stores **LIVE**, and the finance panel's "Run query" works. |

Store 20873's simulator must keep running for the whole demo. It's the "rest of the chain", and its traffic keeps Flink's clock moving, which the QUIET alert needs (story 5).

## Moment 1: the store goes quiet (Act 1's link cut, seen from head office)

**Do:** in Act 1, pause the App Endpoint in Capella and keep taking Register orders in store 10492 (at least 3 over the next few minutes).

**Show:** after about **[N] min** with no orders reaching Confluent from 10492, the Head Office tile turns **⚠ QUIET** and the alert appears: "10492 QUIET · no orders since 07:59". 20873 stays **● LIVE**.

**Say:**
- *Business leader:* "Head office knows within [N] minutes that Market St has gone quiet: not tomorrow, when someone reads a report. And it's one store: Pike & 4th is still selling."
- *Technology leader:* "That's Flink SQL on Confluent Cloud: a session window per store over the order stream. No custom service, no polling the store."

## Moment 2: the link comes back, and every order counts in the minute it was made

**Do:** resume the App Endpoint in Capella, then run `make online` so Edge Server reconnects at once instead of waiting out its retry backoff (up to 5 minutes).

**Show:**
1. Within seconds the tile goes back to **● LIVE**, and the alert reads "BACK · off [x] min · [k] orders caught up".
2. **Live orders:** the outage orders appear with "⟲ arrived [x] min late (outage)".
3. **Sales per minute (store 10492):** flip the toggle.
   - **When arrived:** a gap during the outage, then a spike when the store reconnects. This is what a naive dashboard shows.
   - **When made:** steady bars, with the outage orders back in the minutes they were made. The outage is shaded.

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
| No QUIET alert | Check the 20873 simulator is running: without traffic, Flink's clock doesn't move. Keep talking; it fires once traffic flows. |
| Outage orders don't arrive after Resume | Run `make online` (Edge Server backoff). |
| Anything else | Play the recording (fallback), from the tab opened before the panel. |

## Afterwards

- `make outage-csv` writes `measurements/outage-run-<date>-10492.csv` (made vs arrived per minute) for the slide 20 chart.
- `make demo-down` stops everything that bills except the cluster. Then delete the cluster in the UI if the demo is over (see [infra/confluent/README.md](../infra/confluent/README.md#teardown)).
