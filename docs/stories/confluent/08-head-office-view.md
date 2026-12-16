# Story 8: Head Office view

**Status:** Done (2026-12-16)
**Depends on:** [7 - HQ bridge service](07-hq-bridge-service.md)
**Deck:** slide 21 (demo part 2), slide 17 (the problem it solves)

## Why
The business leader won't read Kafka topics. They need one screen that answers three questions at a glance:
- Which stores are selling right now?
- Did we lose anything in the outage?
- Can finance close?

The Confluent Cloud UI stays open beside it for the technology leader.

## Decision: a new role, not the store's Manager screen
- **Add `hq` (label "Head Office") to `ROLES`** in `webapp/src/edge/config.js`, with a `HeadOffice.jsx` view.
- At onboarding, the `hq` role asks for the **HQ bridge URL** instead of Edge Server credentials. It's the only role that doesn't talk to Edge Server, and its header says so ("Head office · Confluent Cloud").
- The store Manager screen is unchanged. It shows what the store sees, offline or not. Head Office shows what the business sees.

## Layout (one screen, 1440 × 900, no scrolling in the demo)
```
┌─ Head Office · Confluent Cloud ───────────────────────────── pipeline: ● live  lag 0  42 events/min ┐
│ STORES                                    │ ALERTS                                                 │
│ ┌ 10492 Market St ─────┐ ┌ 20873 Pike ──┐ │ 08:01  10492 QUIET  no orders since 07:59             │
│ │ ● QUIET  2 min       │ │ ● LIVE       │ │ 08:11  10492 BACK   off 12 min · 7 orders caught up  │
│ │ last order 07:59     │ │ last 08:02   │ │                                                        │
│ │ today 31 · $214.50   │ │ today 58 ·…  │ │                                                        │
│ └──────────────────────┘ └──────────────┘ │                                                        │
├───────────────────────────────────────────┴────────────────────────────────────────────────────────┤
│ SALES PER MINUTE · store [10492 ▾]        counted by: (● when made) (○ when arrived)              │
│  ▁▂▂▃▂▂▃▂▂▃▂▂▂▃▂ (outage band shaded) ▂▃▂▂▃                                                        │
├───────────────────────────────────────────┬────────────────────────────────────────────────────────┤
│ LIVE ORDERS                               │ FINANCE · today                       [ Run query ]   │
│ 08:11:04  10492  ORD-…  $8.45  made 07:52 │ store  orders  revenue   first   last                 │
│          ⟲ arrived 19 min late (outage)   │ 10492    31   $214.50   06:58   08:10                 │
│ 08:11:04  10492  ORD-…  $5.95  made 07:55 │ 20873    58   $401.20   07:01   08:11                 │
│ 08:11:02  20873  ORD-…  $4.25  made 08:11 │ Iceberg table via Tableflow · query 1.2 s             │
└───────────────────────────────────────────┴────────────────────────────────────────────────────────┘
```

Panels:
1. **Stores:** one tile per store. LIVE (blue) or QUIET (red) **with an icon and a label, never colour alone**. Shows the last order time, and today's count and revenue.
2. **Alerts:** a newest-first list of QUIET and BACK events. BACK shows the outage length and the backlog count.
3. **Sales per minute:** bars for the last 60 minutes for the selected store, with the outage shaded.
   - A toggle switches between **when made** (event time, from `sales_per_store_minute`) and **when arrived** (from order arrival times). This is the slide 20 chart, live: flip it during the demo.
   - Bars use the deck's IBM blue. The outage band is a light red background. Show one series at a time, with the title naming it.
4. **Live orders:** a ticker. Outage orders get a "⟲ arrived N min late" marker.
5. **Finance:** a "Run query" button calls `/hq/finance/query`, then shows the table, its source ("Iceberg table via Tableflow") and the query time.
6. **Pipeline strip** (top right): bridge status, consumer lag, events per minute. A quiet cue for the technology leader.

## What was built (2026-12-15)
- **Role:** `hq` ("Head Office") in `webapp/src/edge/config.js`, with `bridge: true`. Onboarding shows only **HQ bridge URL** (default `http://localhost:8600`) for that role; the store roles still get the same four Edge Server fields (checked in a browser). The header reads "Head office · Confluent Cloud" on IBM blue.
- **View:** [webapp/src/views/HeadOffice.jsx](../../../webapp/src/views/HeadOffice.jsx). It loads `/hq/snapshot`, then applies `/hq/stream` (order, sales, alert, health). If the stream drops and reconnects, it reloads the snapshot.
- **Panels:** all six, as in the layout above.
  - **Stores:** LIVE (● blue) or QUIET (⚠ red, with minutes since), last order, and today's count and revenue (from `sales_per_store_minute`).
  - **Alerts:** QUIET "no orders since…", BACK "off N min · K orders caught up".
  - **Sales per minute:** last 60 minutes, plain SVG bars, outage shaded from the alerts (BACK covers its gap; an open QUIET runs to now). The **when made / when arrived** toggle switches series, and the title names it.
  - **Live orders:** newest 8 by arrival; "⟲ arrived N min late (outage)" when an order reached Kafka 2+ minutes after it was made.
  - **Finance:** "Run query" (today), plus **"Outage orders"** once a BACK alert exists, which runs the outage-window variant for exactly that gap. It shows the query time, and timestamps in local time like the rest of the screen.
  - **Pipeline strip:** bridge connected, total consumer lag, orders per minute.
- Fits **1440 × 900 with no scrolling** (checked with a headless browser screenshot).
- **What the screen shows that's worth saying in the demo:** the store tiles come from Flink and are seconds old, while finance reads the Iceberg table, which lags by Tableflow's commit interval (story 6). Right after a burst of orders, the tile can be ahead of finance by the last few minutes' orders.

## Acceptance criteria
- [x] The `hq` role onboards with only a bridge URL. The other roles show the same fields as before.
- [x] Through an outage run, the 10492 tile goes LIVE → QUIET → LIVE (2026-12-16: QUIET 06:50:23, LIVE 06:52:44 UTC), the alerts list shows both events, and the outage orders appear in the ticker. Confirmed working on screen. The late marker shows for orders 2+ minutes late; that run's orders were about 1 minute late.
- [x] The when made / when arrived toggle switches the chart between the two series. Confirmed working on screen.
- [x] The finance query result includes the outage orders: both orders of the 06:48–06:52 UTC outage (story 6).
- [x] Readable from 2 metres on a shared screen: the minimum font is 14 px (chart axis labels are 11 px SVG text and are supporting detail), and the store tiles (22 px status) and alerts (18 px) are the largest text.
- [x] No new npm dependency for charts: the bars are plain SVG. `package.json` is unchanged.
- [x] No secret in the page: none of the 17 credential values in `.env` appear in the rendered page, and neither do Confluent endpoints.

## Styling
Use the existing `index.css` tokens. The Head Office header uses the deck's IBM blue (`#0F62FE`), to signal visually that this screen belongs to Act 2.
