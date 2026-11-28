# Wiring up Capella App Services (Sync Gateway)

Capella App Services is the cloud sync tier every store's Edge Server talks
to as its own upstream client (see `docs/edge-server-design.md` §2). The
browser-based POS app no longer talks to App Services directly - Couchbase
Lite for JavaScript can't connect to Edge Server, so every screen (Register,
KDS, Pickup, Manager, Label Station) now sits behind Edge Server instead,
which is the one thing that syncs with App Services.

The Couchbase Server SDK is still used, but only by the one-time admin
scripts (`scripts/setup_capella.py`, `seed_data.py`, `generate_orders.py`,
`simulate_traffic.py`) to provision the bucket and load reference data - App
Services needs something to sync *from*. Run those first if you haven't -
see the main README's Setup section.

## One scope, one App Endpoint

**Revision note**: this used to require 4 App Endpoints, one per scope
(`catalog`/`people`/`operations`/`inventory`) - App Services ties one App
Endpoint to exactly one scope, so 4 scopes meant 4 endpoints, 4 sets of
sync functions, 4 CORS configs, 4 copies of the demo credential, and a
4x-repeated `edge-server/etc/config.json` (4 `replications` entries). The
data model is now a single scope (`pos`, all 8 collections - see
`docs/data-model.md`), so this is all one endpoint, done once.

```
wss://<app-id>.apps.cloud.couchbase.com:4984/pos
```

`app/config.py`'s `app_services_url_for_scope()` builds this URL from one
`APP_SERVICES_BASE_URL` - name the endpoint exactly `pos` (matching the
scope name) so that works without extra config.

## 1. Prerequisites (skip if already done)

- Capella cluster with the `brew` bucket created, provisioned, and
  seeded (`scripts/setup_capella.py` + `seed_data.py`) - the App Endpoint is
  created against an existing scope/collections, it doesn't create them.
- An App Services deployment attached to that cluster (**your cluster >
  App Services > Create App Services**, if you haven't already).

## 2. Create the `pos` App Endpoint

1. **App Services > your App Services deployment > App Endpoints > Create
   App Endpoint.**
2. **App Endpoint Name**: `pos` (exact match to the scope name).
3. **Linked Bucket**: select `brew`.
4. **Scope**: select `pos`.
5. **Linked Collections**: link all 8 collections shown in the table
   (`stores`, `menu_items`, `modifiers`, `employees`, `customers`, `orders`,
   `order_status_events`, `stock_levels`) - don't leave any unlinked, or
   that collection just won't sync.
6. Click **Create App Endpoint**.
7. **Attach the sync functions**: still inside this App Endpoint, open
   **(the collection) > Access Control and Data Validation** for each of
   the 8 collections, paste in the matching function from
   `sync-functions.js` (it has 8 functions, one per collection - use the
   one whose comment header names this collection), and **click
   Save/confirm explicitly** for each one - don't assume navigating to the
   next collection saves it for you.
   - **`make sync-deploy`** walks you through this: it copies each of the 8
     functions to your clipboard in turn and tells you which collection to
     paste it into, waiting for Enter between them. No API key needed.
   - **How to know it actually saved** (field-tested the hard way): if a
     document ends up in a channel with the *exact same name as its
     collection* (e.g. a `menu_items` document lands in a channel literally
     called `menu_items`, instead of `public-menu` per our sync function),
     that's Sync Gateway's zero-config default behavior for a collection
     with **no** custom sync function attached - meaning your paste didn't
     save. Go back and redo it. **`make sync`** checks all 8 for you
     (`scripts/verify_sync_function.py` writes a test document per
     collection and reads back the channels App Services gave it).
8. **Enable the Import Filter** for each of the 8 collections - a
   *separate* setting from the sync function above, and easy to miss
   entirely since nothing breaks loudly without it:
   - Still inside this App Endpoint: **Settings > Import Filter > select
     the collection** (repeat per collection).
   - Check **Enable Import Filter**.
   - **⚠️ This box is NOT the same as step 7's Access Control function, and
     the two must never contain each other's content** (field-tested the
     hard way - pasting the wrong one into the wrong box breaks import
     completely, silently, with zero error shown anywhere):
     | | Access Control (step 7) | Import Filter (this step) |
     |---|---|---|
     | Signature | `function (doc, oldDoc) { ... }` | `function (doc) { ... }` - **no `oldDoc`** |
     | Must return | nothing (calls `channel()`/`throw()` as side effects) | `true` or `false` |
     | Valid calls | `channel()`, `requireRole()`, `requireAccess()`, `throw()` | **none of those exist here** - it's plain JS on `doc` only |
     | If you paste the wrong one in | you'd see an obvious error/rejected save | **fails silently** - Sync Gateway treats a filter that calls an undefined function (e.g. `requireRole`) as erroring, and its fail-safe response is to just not import the document. No banner, no console error, nothing - the document simply never gets a `_sync` xattr, forever, until you fix it. |
   - **Replace whatever default function is pre-filled** - Capella
     pre-populates a generic starter template that only imports documents
     where `doc.type == "mobile"`, which silently excludes every document
     this app actually uses (`"menu_item"`, `"order"`, `"store"`, etc. are
     never `"mobile"`). Clear it and use:
     ```js
     function (doc) {
       return true;
     }
     ```
     We don't need import-time filtering for this demo - channel-based
     access (via the sync functions in step 7) already controls who sees
     what.
   - Click **Save** before moving to the next collection - same
     lose-your-changes-if-you-don't warning as step 7.
   - **Why this matters**: import only applies to *future* mutations from
     the moment it's enabled - documents already written by `seed_data.py`
     before you enable this (or before the sync functions in step 7 were
     saved) keep no channels, or the default ones. **Re-running
     `seed_data.py` does not fix that**: App Services skips rewrites whose
     content hasn't changed. Instead, once steps 7 and 8 are done on all 8
     collections, run a **Resync** on the endpoint (take the App Endpoint
     offline → **Resync** → bring it back online), then `make sync` to
     confirm.
9. Click through to **deploy/activate** this endpoint if Capella shows it
   as pending/draft after creation - a newly-created endpoint doesn't
   start serving traffic until it's deployed.

**No CORS setting needed on this endpoint at all.** A browser never talks
to App Services directly in this app - only Edge Server does (as its own
upstream client, server-to-server, which isn't subject to browser CORS in
the first place). The React app's own CORS requirement is a separate,
unrelated concern - see `edge-server/README.md`'s "CORS: Edge Server has
none" section for that (a Caddy proxy in front of Edge Server itself, not
anything configured here).

A missing/misconfigured step above means Edge Server's replication to this
endpoint fails (401/403 in `docker compose logs edge-server`) or a
collection silently never populates - see `edge-server/README.md`'s "Story 3"
section for how to read those errors.

## 3. Create App Users - two credentials on this one endpoint

Both credentials live on the `pos` endpoint (there's only one endpoint now,
so no more "repeat per endpoint"):

1. **Edge Server's own upstream credential** (`store-10492-edge`) - what
   Edge Server itself authenticates to `pos` as (per
   `docs/edge-server-design.md` §2, "one credential per store"). Scoped to
   store 10492 only.
2. *(Optional, debugging only)* a broader demo credential if you ever want
   to inspect data directly against App Services without going through
   Edge Server.

### Scripted (recommended)

```bash
make edge-config    # fills EDGE_SERVER_UPSTREAM_USERNAME/PASSWORD in .env if blank,
                    # and writes Edge Server's config.json with the same values
.venv/bin/python scripts/create_edge_server_upstream_user.py --dry-run   # preview, no network calls
.venv/bin/python scripts/create_edge_server_upstream_user.py             # create/update the App User
```

`APP_SERVICES_BASE_URL` and the admin credential (§4) must be in `.env`
first.

This computes the channel grants from `data/samples/*.json`, narrowed to
store 10492 (see the script's own `compute_channels()`), and sends one
`PUT .../pos/_user/{name}` request via the Admin REST API. It authenticates
using `APP_SERVICES_ADMIN_USERNAME`/`APP_SERVICES_ADMIN_PASSWORD` from
`.env` (falls back to `APP_SERVICES_USERNAME`/`PASSWORD` if unset). The one
extra requirement: **your current IP must already be in this App Service's
Settings > Allowed IP list** - a separate allowlist from the Data API/
replication one, and from the Capella cluster's own.

If you want the old shared multi-store demo credential too (debugging
only, not used by the live app anymore):

```bash
.venv/bin/python scripts/assign_app_service_channels.py --dry-run
.venv/bin/python scripts/assign_app_service_channels.py
```

### Manual (or to understand what the scripts are doing)

**The channels aren't one-per-endpoint - they're one-per-collection**,
because each collection's sync function (`sync-functions.js`) calls
`channel(...)` on its own, independently of the others sharing the
endpoint. The table below shows what each collection's function assigns;
`store-10492-edge`'s actual grant is narrowed to store 10492 only (see
`create_edge_server_upstream_user.py`).

| Collection | Sync function assigns... | Because |
|---|---|---|
| `stores` | `store-{storeId}` | one channel per store document |
| `menu_items` | `public-menu` | same channel for every item - not store-specific |
| `modifiers` | `public-menu` | same channel for every modifier - not store-specific |
| `employees` | `store-{storeId}-staff`, plus `store-{storeId}-espresso` or `store-{storeId}-warming` if that employee is assigned to a station | staff roster is per-store; station-assigned staff also land in their station's channel |
| `customers` | `user-{customerId}` | each customer's profile is its own private channel |
| `orders` | `store-{storeId}` always; `store-{storeId}-espresso` if any line item is an espresso-bar item; `store-{storeId}-warming` if any line item is a warming-station item; `user-{customerId}` if the order has a customer | one order document fans out to every screen that needs to see it |
| `order_status_events` | same pattern as `orders`, but keyed off the event's own `station` field instead of scanning line items | mirrors the order it belongs to |
| `stock_levels` | `store-{storeId}` | ingredient stock is per-store, no per-station split |

**For `store-10492-edge`** (Edge Server's own credential, store 10492 only):

1. Inside the `pos` App Endpoint: **Security > App Users > Create App User**.
2. **App User name**: `store-10492-edge`.
3. **Password**: whatever's in `EDGE_SERVER_UPSTREAM_PASSWORD` (run
   `make edge-config` first if it's blank - it generates one).
4. Leave **Assigned App Roles** empty - this demo doesn't use named App
   Roles, only channel grants.
5. **Assign Channels**: `store-10492`, `store-10492-espresso`,
   `store-10492-warming`, `store-10492-staff`, `public-menu`, plus one
   `user-{customerId}` per store-10492 customer (`user-cust_99214`,
   `user-cust_10045` for the seeded sample data).
6. Click **Create App User**.

## 4. Configure `.env`

```bash
APP_SERVICES_BASE_URL=wss://<app-id>.apps.cloud.couchbase.com:4984
EDGE_SERVER_UPSTREAM_USERNAME=store-10492-edge
EDGE_SERVER_UPSTREAM_PASSWORD=...   # whatever you set in §3

# Optional - only if you want the Admin API scripts using a different
# credential than the App Users they create. Leave blank to reuse the
# username/password each script already needs.
APP_SERVICES_ADMIN_USERNAME=
APP_SERVICES_ADMIN_PASSWORD=
```

`make edge-config` fills the two `EDGE_SERVER_UPSTREAM_*` values for you if
they're blank. If you change the password later, run
`make edge-config FORCE=1` and `docker restart brewpos-edge-server` so
Edge Server uses the new one.

Find `<app-id>` on the App Services deployment's overview page in Capella.
No scope name goes on the end here - `create_edge_server_upstream_user.py`
appends `/pos` itself (see `app_services_url_for_scope()` in
`app/config.py`).

## 5. Verifying it's working

1. **`make test`** - every line should be `OK`: the cluster, the `pos`
   endpoint as `APP_SERVICES_USERNAME`, the Admin API, and the endpoint as
   `store-10492-edge`. An empty-body `403` means your IP isn't in the App
   Service's Allowed IP Addresses; a `401` means a wrong password.
2. **`make sync`** - a ✓ for all 8 collections means every sync function
   is saved and assigning the right channels.
3. **`make dev`** - before starting the web app it prints the Capella
   replication status (`Idle` is healthy) and the document count per
   collection in Edge Server. With the sample data, expect roughly
   `stores=1, menu_items=24, modifiers=23, employees=5, customers=1` plus
   store 10492's orders, events and stock. Edge Server only holds store
   10492's data - that's its channel grant doing its job.
4. Place an order on the Register, then check the KDS views - the line
   item should appear **without a page refresh**.
5. If something's stuck: `make edge-logs` (upstream replication errors
   show there), then the browser console (each Edge Server REST call logs
   its own errors - see `webapp/src/edge/`).

## Appendix: full channel reference

Channels are assigned per-collection by `sync-functions.js`, not per
endpoint (there's only one endpoint now, but the assignment logic hasn't
changed) - §2 step 7's per-collection table is the source of truth.

| Channel | Carries | Subscribed by |
|---|---|---|
| `store-{storeId}` | Store doc, full order/event/stock stream for that store | Pickup board, manager dashboard, register writes |
| `store-{storeId}-espresso` | Orders/events touching the espresso bar | Espresso Bar KDS |
| `store-{storeId}-warming` | Orders/events touching the warming station | Warming Station KDS |
| `store-{storeId}-staff` | Employee roster for that store | Store staff login screens |
| `public-menu` | menu_items, modifiers | Register (menu is not store-specific) |
| `user-{customerId}` | That customer's own profile + orders | Loyalty/mobile lookups |

A single `order` document commonly lands in 3-4 channels at once (its
store, one or both station channels, and the customer's personal channel)
- that's intentional: one write fans out to every device that needs to see
it, and it's why Edge Server's local RBAC (collection-level, not
channel-level - see `docs/edge-server-design.md` §3c) still needs
client-side station filtering even though the cloud-side channel routing
is already precise.

This demo doesn't use named **App Roles** at all (every App User created
in §3 has an empty role list) - access is entirely channel-based. The
sync functions do still call `requireRole("manager")` on writes to
`stores`/`menu_items`/`modifiers`/`employees`/`customers`, which is simply
never satisfied since nothing in this app writes to those collections -
reads don't need it.
