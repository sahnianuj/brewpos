# Story 6: Printed-acknowledgment write-back

**Status:** Done (2026-08-26) - built and verified together with story 5
(same view, `webapp/src/views/Label.jsx`) - see story 5's Result line for
the end-to-end verification.
**Depends on:** [5 - React app + Edge Server REST/SSE client](05-react-app-and-edge-server-client.md)

> **Revision note (2026-08-26)**: mechanism unchanged from the original
> plan - `label-1` writes an `order_status_events` doc via a REST `PUT`
> instead of a native `Replicator` push, but the write shape, the RBAC
> grant it depends on, and the negative test below are all the same.
> Keyspace is now `store.pos.order_status_events` (single scope - see
> story 2's revision note), not `store.operations.order_status_events`.
>
> **Second revision, same day - this event is no longer pure audit
> trail.** Originally: "not that the item is done, just that it was seen"
> - a record with zero downstream effect on any other view's query. Now:
> `Kds.jsx` (story 5) filters its queue on the *existence* of this exact
> event (matched by `orderId`+`lineItemId`) before a fresh `QUEUED` item is
> allowed to appear at all - a deliberate workflow change (label before
> prep, not KDS and Label as two blind independent consumers). This event
> is now load-bearing for what KDS shows, not just a receipt - worth
> knowing before changing its shape or the fields the KDS-side join keys
> on (`orderId`, `lineItemId`, `scope`, `actorRole`).

## Why

Closes the loop - proves a write from the React Label Station view reaches
Capella exactly like any other role's write (Register creating an order,
KDS advancing a line item, Pickup completing an order) - all now going
through the same Edge Server REST write path, not a special case. Also
now the actual gate between "order placed" and "visible on KDS" - see the
revision note above.

## Story

As a barista, after I print and stick a label on the cup/bag I want to
acknowledge it, so it drops off my own queue **and** hands the ticket off
to that station's KDS - the label is meant to go on the cup before prep
starts, so KDS shouldn't show the item until the label's been dealt with.

## Scope / Acceptance criteria

- [x] "Simulate Print" action on each label card (in `webapp/`'s `/label`
      view) renders the exact layout finalized in story 5 (field mapping +
      mockup) full-screen or to a log, standing in for what a real thermal
      printer would receive - no real printer integration this release.
- [x] `edge-server/etc/users.json`'s `label-1` already holds `write` on
      `store.pos.order_status_events` (added as part of the RBAC expansion
      in story 4's revision - confirm it's actually there before assuming
      it, per this repo's own "verify, don't assume" practice).
- [x] "Acknowledge Printed" does a REST `PUT` creating a new
      `pos.order_status_events` document via `webapp/src/edge/writes.js`,
      e.g.:
      ```json
      {
        "type": "order_status_event",
        "eventId": "evt_label_<timestamp>_<random>",
        "orderId": "ORD-10492-8801",
        "storeId": "10492",
        "scope": "LINE_ITEM",
        "lineItemId": "line_1",
        "fromStatus": "QUEUED",
        "toStatus": "QUEUED",
        "station": "ESPRESSO_BAR",
        "actorId": "label-1",
        "actorRole": "LABEL_STATION",
        "note": "label printed",
        "timestamp": "2026-08-24T18:35:00Z"
      }
      ```
      `fromStatus`/`toStatus` both stay `QUEUED` deliberately - this event
      records that a label was printed, not a lifecycle transition; **not**
      a change to `orders.items[].status` at all (that lifecycle is owned
      by the KDS write path - see story 5's `/kds/*` scope - and stays
      untouched here). **Revised 2026-08-26**: the line about "KDS/Pickup/
      Manager queries are unaffected" no longer holds for KDS specifically
      - `orders.items[].status` itself is untouched by this write, but
      KDS's own query now checks for this event's *existence* before
      showing a fresh `QUEUED` item at all (story 5's revision). Pickup and
      Manager are genuinely unaffected either way - neither one queries
      `order_status_events`.
- [x] The written event propagates Edge Server → Capella and is visible in
      Capella's own document browser within a few seconds - no restart, no
      manual trigger. Edge Server's `replications` entry is already
      bidirectional (story 3's revision note), so no config change needed
      here specifically for this write path.
- [x] The excluded-from-queue filter from story 5 now works for real: an
      acknowledged item drops off the label screen (its `useLiveQuery`
      re-fires on the write, same as every other live view).
- [x] **Negative test, actually run and documented**: `label-1` attempts a
      write to `store.pos.orders` (which only ever grants `read` to
      `label-1` - this device never touches the order lifecycle) - confirm
      `403`. This is the concrete demonstration of collection-level
      enforcement, same test shape as the original story, just re-run
      against the new keyspace.

## Out of scope

- Real printer integration (ESC/POS, Bluetooth, vendor SDK) - a distinct,
  hardware-dependent future effort, unchanged from the original scope.

## Technical notes

- The write-permission model this story exercises was fully confirmed in
  story 4 (both originally and after its RBAC-expansion revision) - no open
  mechanism question remains, only the application-level work of actually
  performing the write from `webapp/src/edge/writes.js`.
- Confirm Edge Server's write-revision semantics (does a `PUT` need a `rev`
  query param / `_rev` body field, like CouchDB/Sync Gateway's REST API, or
  something else) empirically before implementing this, if story 5 hasn't
  already nailed it down for the Register's order-creation writes - same
  endpoint, same semantics, no reason to re-derive them twice.

## Open questions / risks

- None significant - the local-write-access question this story would
  otherwise need to answer was already resolved in story 4.
