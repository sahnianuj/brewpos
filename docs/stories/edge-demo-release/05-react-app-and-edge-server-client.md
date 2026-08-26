# Story 5: React POS app + Edge Server REST/SSE client (all roles)

**Status:** Done (2026-08-26)
**Depends on:** [4 - Define local device RBAC](04-define-local-device-rbac.md)

**Result**: `webapp/` (Vite + React) built and verified end-to-end in a
real browser (Playwright-driven, not just unit-level) against the live
Edge Server instance: Register (menu/customize/cart/submit), both KDS
views (live queue, Start/Mark Ready), Pickup (READY board, mark picked
up), and Manager (stats + table) all confirmed working with real data,
live SSE updates with no manual refresh, and zero console errors on the
clean run. One correction to this story's own draft, found while
building it - see the "Corrected finding" note below.

**Second correction, found after real usage (not caught by the initial
verification above)**: `useLiveQuery`'s first implementation only
retried a *failed initial connection* - if a stream that was already
successfully established later dropped (idle timeout, network blip, Edge
Server restarting), nothing reconnected it, and that view silently
stopped receiving updates until manually reloaded. Root cause: the native
`EventSource` API auto-reconnects on a drop for free, but can't send the
`Authorization` header Edge Server requires, so `query.js` hand-rolls SSE
parsing over `fetch()` instead - which doesn't auto-reconnect unless
explicitly told to, and the first version didn't. Fixed: `query.js` now
distinguishes an intentional close from a drop and reconnects + re-syncs
on the latter. Verified by hard-restarting the `edge-server` container
mid-session (a harder failure than a normal idle timeout) and confirming
an already-open KDS view recovered and showed a newly-placed order live,
with no reload. See `webapp/README.md`'s Known gotchas for the same
writeup.

> **Revision note (2026-08-26)**: this story originally covered only the
> Flutter label station's screen (stories 5/6 handled bootstrap/sync
> separately). It now covers **the whole React app** - bootstrap, the
> Edge Server REST/SSE client layer, and every role's view, including the
> label screen this story was originally scoped around. Stories 5/6 are
> superseded and folded in here rather than kept separate, since "bootstrap
> a blank React app" isn't a distinct milestone worth its own story the way
> "bootstrap a Flutter app" was.

## Why

This is where the epic's whole point gets proven or not: **the customer's
new React POS must have full feature parity with the original app** -
Register (menu browse, customize, cart, submit), KDS (station queue,
Start/Mark Ready), Pickup (READY board, mark picked up), Manager (stats +
orders table) - not a narrower demo of just the label station's slice.
Nothing in the rewrite should be a step backward in what the app actually
does; only *how it syncs* changes (Edge Server + REST/SSE instead of direct
Capella + Couchbase Lite).

## Scope: the React app itself

- [x] `webapp/` - Vite + React (plain JS, matching this repo's existing
      no-TypeScript style). **No router** - deviated from the original plan
      here: each device/tab picks exactly one role at onboarding (story 7)
      and keeps it for the whole session, so there's no multi-page
      navigation to route between, just a `role -> view` switch in
      `App.jsx`. Simpler than wiring `react-router-dom` for a app shape
      that never actually needs more than one reachable view per session.
      No heavy state library needed either.
- [x] `webapp/src/edge/client.js` - base URL + Basic-auth credential (from
      `localStorage`, set by story 7's onboarding screen), keyspace helper
      (`store.pos.<collection>`), a thin `fetchJson()` wrapper.
- [x] `webapp/src/edge/query.js` - `runQuery(sql, params)` →
      `POST /{keyspace}/_query` using the confirmed `FROM _` convention
      (collection is implicit in the URL path - see story 2); a
      `useLiveQuery(sql, params, watchCollections)` hook that runs the
      query once, opens an SSE subscription to the relevant collection(s)'
      changes-feed, and re-runs the query on any event. This is the direct
      replacement for the old `Query.addChangeListener` live-query pattern
      - same "just re-fire on change" behavior, simplest correct approach
      for this demo's scale (no incremental diffing).
- [x] `webapp/src/edge/writes.js` - `getDoc`/`putDoc` using Edge Server's
      confirmed revision semantics (confirm empirically against the live
      instance before coding against it, same as every other Edge Server
      behavior in this repo - don't assume CouchDB-style `_rev` handling
      without checking).
- [x] `webapp/src/edge/ids.js`, `webapp/src/edge/orderLogic.js` - **ported
      near-verbatim** from `app/static/js/cbl/{ids,orderLogic}.js` (being
      removed from `app/` as part of this rewrite) - both are already pure
      functions with zero CBL dependency, so this is a copy + import-path
      fix, not a rewrite. `orderLogic.js` still emits a `channels` array on
      order documents - still needed, since Capella's `sync-functions.js`
      (unchanged) still does its own channel-based routing on top of
      whatever Edge Server forwards upstream.
- [x] Styling: `app/static/css/style.css`'s design language (Starbucks-green
      palette, `.topbar`, `.sync-banner`, `.card`, `.ticket`, `.menu-grid`)
      ported into `webapp/src/` - reuse, don't redesign.

## Scope: full feature parity per role - the lead acceptance criterion

Each view below must do everything its `app/static/js/*.js` predecessor
did, ported to the REST/SSE client above. This is not a suggestion - a
React app that only renders the label screen does not satisfy this story.

- [x] **`/register`** (← `pos.js`/`pos.html`): menu grid grouped by
      category (Beverage/Food), customize modal (size, per-type
      customizations, quantity), running cart with remove, submit order -
      writes `pos.orders` + a `PAID` `pos.order_status_events` doc via
      `orderLogic.js::createOrder` (tax calc, price snapshot, station
      routing all unchanged), and decrements `pos.stock_levels` per
      ingredient. Loyalty customer picks their own name automatically;
      guest orders require a typed name (unchanged validation). **The
      store-switcher dropdown is dropped** - this Edge Server instance and
      its upstream credential are scoped to store 10492 only (see story
      3's revision note), so there's nothing else to switch to.
- [x] **`/kds/espresso`, `/kds/warming`** (← `kds.js`/`kds.html`): live
      station queue (`QUEUED`/`IN_PREPARATION` items for this station),
      Start/Mark Ready buttons advancing via `orderLogic.js::advanceLineItem`
      (unchanged cascade logic: first item starting prep bumps the order to
      `IN_PREPARATION`, last item reaching `READY` bumps the order to
      `READY`). Station filtering happens client-side (both KDS roles share
      the `kds-1` local user per story 4 - Edge Server has no per-station
      RBAC primitive locally, so this filter is load-bearing for access
      control too, not just query shape - same finding story 4 already
      established for the label station, now true for KDS as well).
      **Revised 2026-08-26**: a `QUEUED` item no longer appears the instant
      an order is placed - it now waits for its own Label Station
      "Acknowledge Printed" event (see story 6) before showing up here.
      Deliberate workflow change, not a bug: the label goes on the cup
      before prep starts, so the ticket shouldn't jump ahead of it.
      Items already past `QUEUED` (someone already clicked Start) are
      exempt from the gate - it only governs when an item first appears,
      not ones already in prep. Espresso and Warming stay two fully
      independent queries/queues either way.
- [x] **`/pickup`** (← `pickup.js`/`pickup.html`): board of `READY` orders,
      "Mark Picked Up" advancing via `orderLogic.js::completeOrder`.
- [x] **`/manager`** (← `manager.js`/`manager.html`): read-only stat tiles
      (active/completed/revenue/avg order value) + a recent-orders table.
      Never writes.
- [x] **`/label`**: the original scope of this story - see the mockup and
      field mapping below. **Revised 2026-08-26**: originally one device
      scoped to a single station (matching the label-station credential's
      RBAC grant, which has no per-station primitive anyway - story 4).
      Now shows **both** stations' items on the same shared device -
      printing/acknowledging a label is what gates that specific item onto
      its own station's KDS (see above), so one Label Station has to be
      able to act on every station's items, not just one. Each card still
      shows its own station chip.

## The label screen specifically

As a barista at a station, I want a label to print the moment an order with
one of my items comes in - before I start making it - so it goes on the
cup/bag from the start of prep, the same way a cup sticker works today.

**Live mockup, built from a real seeded order (`ORD-10492-8801`)**:
**https://claude.ai/code/artifact/30148b7b-cb07-4bc9-aa7c-27de876cd4fc**

```
┌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┐
  ORDER LABEL             STORE 10492

  FOR
  Jordan Lee

  Caffe Latte
  GRANDE

  + Oat Milk               $0.80
  + Extra Shot              $0.90

  [ESPRESSO BAR]           printed 8:35 AM
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
  ORD-10492-8801 · line_1        |||‖|
└──────────────────────────────────┘
```

**One label per line item, not per order.** Field mapping (everything
comes from `pos.orders` - nothing else needs to be looked up):

| Printed line | Source field(s) | Notes |
|---|---|---|
| For | `orders.orderName` | Fall back to `"Guest"` if somehow null. |
| Item + size | `orders.items[].name`, `.size` | Snapshotted at order time. |
| Customization lines | `orders.items[].customizations[].label`, `.extraCharge` | One line per customization; `"No customizations"` when empty. Show charge only when `> 0`. |
| Station chip | `orders.items[].station` | `ESPRESSO_BAR` → "Espresso Bar", `WARMING_STATION` → "Warming Station". |
| Order ref | `orders.orderId` + `items[].lineItemId` | Small, footer-level. |
| Store | `orders.storeId` | Small, footer-level. |
| Printed at | **not a document field** | The device's own local clock at render time. |

Query - now genuinely runs through Edge Server's REST `_query` endpoint
(unlike the original Flutter version, which had to flag this as untested
against `cbl_flutter`'s query API - that ambiguity is gone, this is the
same REST path every other view uses):

```sql
SELECT META(o).id AS orderKey, o.orderId, o.orderName, o.storeId,
       i.lineItemId, i.name, i.size, i.station, i.customizations
FROM _ AS o
UNNEST o.items AS i
WHERE o.storeId = $storeId
  AND i.station = $station
```

**Corrected finding, broader than story 6's original one**: `i.*` doesn't
just nest fields under key `i` for UNNEST projections specifically - **any**
`SELECT alias.* FROM _ AS alias` nests the whole row under `alias`,
confirmed empirically against `stores`/`orders`/`customers` with no UNNEST
involved at all (e.g. `SELECT s.* FROM _ AS s` returns `[{"s": {...}}]`,
not a flat row). Every query in `webapp/src/views/*.jsx` lists fields
explicitly for this reason, not just the UNNEST-based ones.

- [x] New matching items appear live, no manual refresh (SSE changes-feed) -
      confirmed via a real order placed on `/register` appearing on the
      Label Station view within ~3s.
- [x] Items already printed (story 6) are excluded from the queue.

## The primary success signal - revised 2026-08-26 for the KDS print-gate

**Place a real order on `/register`** (not a scripted/seeded one) with at
least one item for a given station, and confirm it shows up live on the
**Label Station** view within a couple of seconds, no manual refresh -
**not** on that station's KDS view yet, which is the whole point of the
gate (story 5/6's revision - see there for why). Then tap **Acknowledge
Printed** on that item and confirm it shows up live on the matching KDS
view within a couple of seconds after that. `generate_orders.py`/
`simulate_traffic.py` are for keeping screens busy during a demo (story
8), not the proof sync works.

## Out of scope

- The print action itself and the printed-acknowledgment write - story 6.
- Real printer integration - out of scope for this whole epic.

## Technical notes

- Confirm Edge Server's changes-feed endpoint shape and write-revision
  semantics empirically before building `useLiveQuery`/`writes.js` against
  them - see story 2's revision note for the same practice applied to the
  `_query` endpoint.
