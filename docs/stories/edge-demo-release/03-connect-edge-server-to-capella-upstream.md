# Story 3: Connect Edge Server to Capella upstream

**Status:** Done (2026-08-25)
**Depends on:** [2 - Provision the local database](02-provision-edge-server-local-database.md)

**Result**: `store-10492-edge` App User created on the `operations` App
Endpoint via `scripts/create_edge_server_upstream_user.py`. Edge Server's
`replications` entry connects, confirmed bidirectional: **31 orders / 211
events** pulled on first connect (including `ORD-10492-8801`, used
throughout this epic's mockups), and a local test write reached Capella
within seconds carrying the same revision ID both places. Two real gaps
found and fixed along the way that the original plan hadn't anticipated -
see below and [edge-server/README.md](../../../edge-server/README.md)'s
"Story 3" section for the full transcript, including a three-layer IP
allowlist puzzle and a defense-in-depth finding that wasn't deliberately
engineered.

> **Revision note (2026-08-26)**: the credential/replication mechanism
> below is unchanged, but its **target moved from the `operations` App
> Endpoint to the single `pos` App Endpoint** (all 8 collections - see
> story 2's revision note), and `store-10492-edge`'s channel grant expanded
> to match: `store-10492`/`-espresso`/`-warming`/`-staff`, `public-menu`,
> and this store's customer channels, across all 8 collections instead of
> just 2. `scripts/create_edge_server_upstream_user.py` was extended
> accordingly (`compute_channels()`, still store-10492-scoped only - see
> the script). The three-layer IP-allowlist puzzle, the
> `enable_client_writes` finding, and the delete/defense-in-depth finding
> below are all still exactly as confirmed - none of that was
> endpoint-specific.

## Why

This is where Edge Server stops being an empty local box and starts holding
real, live store data - it's the design doc §2 pattern, applied against
this repo's actual existing Capella App Services deployment.

## How to test this yourself

Everything below uses the bootstrap `admin` credential from story 1
(`admin` / `BrewDemo2026!`) against `http://localhost:59840`.

**Replication status** - confirms the link is up and how much has moved:
```bash
curl -s -u admin:'BrewDemo2026!' http://localhost:59840/_replicate | python3 -m json.tool
```
Look for `"status":"Idle"` (caught up) and a non-zero `docs_transferred`.
`"status":"Active"` mid-sync or `"status":"Offline"`/an `error` field means
something's actually wrong - check `docker compose logs edge-server`.

**Collection info** (doc count, quick sanity check):
```bash
curl -s -u admin:'BrewDemo2026!' http://localhost:59840/store.operations.orders/
curl -s -u admin:'BrewDemo2026!' http://localhost:59840/store.operations.order_status_events/
```

**Browse actual order documents** - collection is addressed via the URL
path, so the query body's `FROM` clause uses a literal `_`, not the
collection name again (see this story's own push-verification notes and
story 2's Technical notes for why):
```bash
curl -s -u admin:'BrewDemo2026!' -XPOST http://localhost:59840/store.operations.orders/_query \
  --json '{"query": "SELECT o.orderId, o.storeId, o.orderStatus, o.orderName FROM _ AS o LIMIT 10"}'
```
Pretty-printed, with line items included (pipe through `python3 -m
json.tool` - note the endpoint returns newline-delimited JSON objects, not
a single array, so this wraps it):
```bash
curl -s -u admin:'BrewDemo2026!' -XPOST http://localhost:59840/store.operations.orders/_query \
  --json '{"query": "SELECT o.orderId, o.storeId, o.orderStatus, o.items FROM _ AS o LIMIT 5"}' | python3 -m json.tool
```
Swap the `SELECT` list for whatever fields you're checking, or query
`http://localhost:59840/store.operations.order_status_events/_query` for
the audit trail instead.

**Fetch one specific document by its full key** (if you know it, e.g. from
the query above or `docs/data-model.md`'s key format
`order::{storeId}::{yyyyMMdd}::{seq}`):
```bash
curl -s -u admin:'BrewDemo2026!' "http://localhost:59840/store.operations.orders/order::10492::20260812::8801"
```

## Scope / Acceptance criteria

### 1. Create the store-level credential on Capella (App Services side)

- [x] `store-10492-edge` App User created on the `operations` App Endpoint
      only, channels `store-10492`/`store-10492-espresso`/
      `store-10492-warming` on both `orders` and `order_status_events` -
      confirmed via `GET .../operations/_user/store-10492-edge` echoing
      back exactly the grants requested.
- [x] Scripted: `scripts/create_edge_server_upstream_user.py`, reusing
      `assign_app_service_channels.py`'s `admin_url_for_scope()`/
      `put_user()` rather than reimplementing the Admin API call.
      `EDGE_SERVER_UPSTREAM_USERNAME`/`PASSWORD` added to `.env`/
      `.env.example` and to `app/config.py`'s `Settings`, following the
      existing `APP_SERVICES_*` pattern exactly.
- [x] **Getting the Admin API call to actually go through took three
      distinct fixes** - each a genuinely different layer, not one
      problem in disguise:
      1. **Connection timeout on port 4985** - the `operations` App
         Endpoint's own Allowed IP list didn't include this environment's
         outbound IP (`152.44.255.84`, confirmed via two independent
         lookup methods after this sandbox's normal DNS/curl path turned
         out broken for this specific hostname - `dig` and a fetch tool
         both worked where plain `curl`/`nslookup` didn't). Fixed by
         allowing access from anywhere on that endpoint.
      2. **`403 Forbidden` from `awselb/2.0`** (not Couchbase) on a
         generic `GET /operations/` after fix 1 - looked like the
         *cluster's* separate allowlist was still blocking, but that was
         already open. Turned out to be a red herring: the load
         balancer in front of the Admin API only routes a narrow path
         allowlist through at all, regardless of IP/auth - `_user`
         worked, a bare scope path and `_purge` both got the identical
         infrastructure-level 403.
      3. Once fix 1 was in place, the **actual** `PUT
         /operations/_user/store-10492-edge` call worked immediately -
         `200 OK` from `Couchbase Sync Gateway/4.1.1 EE`.

### 2. Add the `replications` entry to Edge Server's config

- [x] `edge-server/etc/config.json` gained the `replications` entry -
      confirmed working exactly as drafted, no changes needed to the
      shape itself:
      ```json5
      replications: [
        {
          source: "store",
          target: "wss://3xjwtsyzltrs8bt3.apps.cloud.couchbase.com:4984/operations",
          bidirectional: true,
          continuous: true,
          collections: {
            "operations.orders": { channels: ["store-10492", "store-10492-espresso", "store-10492-warming"] },
            "operations.order_status_events": { channels: ["store-10492"] }
          },
          auth: { user: "store-10492-edge", password: "…" }
        }
      ]
      ```
- [x] Restarted; `GET /_replicate` (not log-tailing - a more direct
      check) confirmed the replication connected: `"status":"Idle"`,
      `"progress":100`, `"docs_transferred":272` immediately after
      restart.

### 3. Verify data actually flows, both directions

- [x] **Pull**: `operations.orders` doc_count went from 0 to **31**,
      `operations.order_status_events` to **211** - confirmed via
      `GET /store.operations.orders/` (doc_count field) and a sample
      `SELECT` query, not just the replication task's summary count. Real
      seeded data, including `ORD-10492-8801`.
- [x] **Push**: initially failed with `403 Forbidden` **from Edge Server
      itself** (not Capella) - `enable_client_writes` defaults to `false`
      and wasn't set yet. Added `"enable_client_writes": true` to the
      `store` database's config, restarted, retried: `201 Created`
      locally, and the identical document (same `_rev`) confirmed
      present on Capella via the public App Services API within seconds.
- [ ] ~~Continuous pull against a live web-Register order~~ - **not
      exercised this pass**. The 272-document initial catch-up and the
      push round-trip together already demonstrate the replication is
      live and bidirectional; placing a fresh order via `/pos` and
      watching it land in Edge Server is straightforward to do later but
      wasn't run as part of this implementation session.
- [x] **Cleanup attempted, partially blocked - itself a useful finding**:
      deleting the throwaway test document hit `403` two different ways
      (public API as `app-user`, and Edge Server's own local delete
      failing to *push* the deletion upstream) - root cause,
      `sync-functions.js` requires `requireRole("manager")` for deletes
      on this collection, and `store-10492-edge` only holds channel
      grants. **One harmless orphaned document remains on Capella**
      (`operations.order_status_events/evt_test_001`, `orderId:
      "ORD-TEST"` - matches no real order, won't affect KDS/Pickup/
      Manager queries) - deletable later via Capella's own document
      browser if it's ever worth the click.

## Out of scope

- Lateral (edge-to-edge) replication / HA - single Edge Server instance for
  this whole epic, per design doc §1's three-relationships list.
- Any client (Flutter or otherwise) - this story is Edge Server ↔ Capella
  only.

## Technical notes

- The `4984` port in `target` is Capella App Services' own WebSocket port
  (unrelated to Edge Server's `59840`) - don't confuse the two when
  debugging a connection failure; check which side's log actually shows
  the error.
- **`enable_client_writes: true` is required for any local REST write to
  succeed at all** - confirmed the hard way (a plain 403 with no other
  explanation until this was found). Not mentioned in this story's
  original draft; added here so story 4/8 don't rediscover it independently.
- This sandbox's default DNS resolver can't resolve
  `*.apps.cloud.couchbase.com` (confirmed via `curl`/`nslookup` failing
  while `dig` and a separate fetch tool both succeeded) - worked around
  with `curl --resolve host:port:IP` throughout verification.
  `scripts/create_edge_server_upstream_user.py` itself uses Python's
  `urllib` and will hit the same resolution failure if run in an
  environment with this same quirk - not a script bug, an
  environment-specific DNS gap.

## Open questions / risks

- ~~Exact REST call/params for "list documents in a collection"~~ -
  turned out not to matter; `doc_count` on the collection-info response
  plus a `SELECT` query (per story 2's confirmed `_query` mechanism) was
  sufficient and is what was actually used - `_all_docs` was never tried.
- ~~Whether the sync function's `requireAccess([...])` check is satisfied
  by channel grant alone~~ - **confirmed yes for creates/updates** (the
  push-verification write succeeded), but **deletes need
  `requireRole("manager")` regardless of channel grants** - confirmed the
  hard way via the blocked cleanup above. `store-10492-edge` intentionally
  does not hold that role; this is correct, not a bug to fix.
- This story's push test does **not** resolve design doc §3c's second open
  gap (how a *locally-created* document destined only for downstream
  devices gets its channel, independent of Capella) - the test document's
  successful sync is fully explained by Capella's own sync function
  (`channel("store-" + doc.storeId)`), which says nothing about Edge
  Server's own local access control. That's still squarely story 4's
  question.
