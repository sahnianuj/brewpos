# Brew POS Demo (Couchbase Capella + Edge Server + React)

A working point-of-sale demo modeled on how a modern coffee shop chain splits an
order across fulfillment stations - a register that takes the order, an
espresso bar and a warming station that each see only their own line
items, and a pickup board that lights up once every item is ready. It
exists to show a customer two things at once: a realistic **document data
model** for a high-throughput retail order system, and **real edge sync in
action** - Register, KDS, Pickup, Manager, and a Label Station are all
one React app, every role talking to **Couchbase Edge Server** over REST
+ Server-Sent Events, which in turn syncs to **Capella App Services**. No
polling in the app itself - a write on the Register shows up on the right
KDS screen live because Edge Server's changes-feed pushed it there, which
you can watch happen.

Sample data for every collection lives in `data/samples/`; loading it into
Capella (so App Services, and through it Edge Server, has something to
sync from) is a one-time admin step, covered below.

## Demo

![An order placed on the Register appearing live on the Espresso KDS, Warming Station KDS, and Manager Dashboard, with no refresh or polling](docs/media/pos-demo-preview.gif)

An order goes in on the Register and shows up live on both KDS screens and
the Manager Dashboard as it moves from queued to prepping to completed -
no refresh, no polling.

## Contents

- [Demo](#demo)
- [Architecture](#architecture)
- [Data model](#data-model)
- [Prerequisites](#prerequisites)
- [Setup](#setup)
- [Configuring App Services](#configuring-app-services)
- [Running the app](#running-the-app)
- [Guided demo script](#guided-demo-script)
- [Project layout](#project-layout)
- [Extending the demo](#extending-the-demo)
- [Troubleshooting](#troubleshooting)

## Architecture

```
       Browser (webapp/, one React SPA, role picked at first launch per tab)
   Register | KDS Espresso | KDS Warming | Pickup | Manager | Label Station
                                    │
                                    │  fetch() - Basic auth per device role,
                                    │  REST CRUD + SQL++ _query + SSE changes-feed
                                    ▼
                    Caddy proxy (edge-server/, CORS + HTTPS/HTTP2)
                                    │
                                    ▼
                     Edge Server (Docker, edge-server/)
              local db `store`, single scope `pos`, all 8 collections
              local users.json: one credential per role, collection-level
                                 read/write (no channel concept locally)
                                    │  1 `replications` entry
                                    ▼
                Capella App Services - single `pos` App Endpoint
                       sync-functions.js route every write by channel
                                    │
                                    ▼
                          Capella Server bucket `brew`
```

**Why Edge Server sits in the middle at all, not just Capella directly**:
Couchbase Lite for JavaScript cannot connect to Edge Server at all (a
documented SDK limitation). So every role talks to Edge Server over plain
REST/SSE instead (`webapp/src/edge/`, no Couchbase Lite anywhere in the
browser), and Edge Server is the thing that actually replicates to
Capella. This also means the store keeps working over its own LAN even if
the WAN link to Capella drops - see [Guided demo script](#guided-demo-script)'s
offline-resilience step.

The Couchbase **Server SDK** (`app/db.py`, `app/repositories/`,
`app/services/order_service.py`) backs the one-time admin scripts in
`scripts/` that provision the bucket and load reference data - App
Services (and Edge Server, downstream of it) needs something to sync
*from*. Neither the live app nor Edge Server imports them.

## Data model

Bucket **`brew`**, 1 scope, 8 collections:

| Scope | Collection | Holds |
|---|---|---|
| `pos` | `stores`, `menu_items`, `modifiers` | Reference data - stores, drink/food recipes, milk/syrup/topping pricing |
| `pos` | `employees`, `customers` | Staff roster + loyalty profiles |
| `pos` | `orders`, `order_status_events` | The order itself, plus an append-only audit trail of every status change |
| `pos` | `stock_levels` | Per-store ingredient stock, decremented as orders are placed |

One scope keeps this simple end to end: Edge Server needs exactly one App
Endpoint and one `replications` entry to sync all 8 collections.

Full schema, one real sample document per collection, the
entity-relationship diagram, and the exact N1QL/SQL++ indexes/queries this
app runs (both server-side and via Edge Server's REST `_query`):
**[docs/data-model.md](docs/data-model.md)**.

**A note on menu images**: each `menu_item` has an `imageUrl` +
`imageSource` field. All items currently use a generated, brand-neutral
placeholder card (`imageSource: "placeholder"`). Swap in licensed assets
from your own DAM for a customer-facing build.

## Prerequisites

- **Docker** (for Edge Server + its CORS/HTTPS proxy).
- **Node.js 20+** and npm (for `webapp/`).
- **Python 3.10+** (for the one-time admin scripts only - not the live app).
- A modern browser. Self-signed-cert trust for Edge Server's local HTTPS
  proxy needs a one-time step - see [Running the app](#running-the-app).
- A Couchbase Capella cluster (a free trial cluster is enough) with:
  1. A bucket named `brew` (Databases → your cluster → Buckets →
     Create Bucket - Capella ties bucket creation to storage/pricing
     settings, so this one step has to happen in the UI, not this repo's
     scripts).
  2. A database credential (Settings → Database Access) with read/write
     on that bucket, for the admin scripts.
  3. Your machine's IP allowed (Settings → Allowed IP Addresses), or
     "Allow Access from Anywhere" for a throwaway demo cluster.
  4. **Capella App Services** enabled on that cluster, with a single
     `pos` App Endpoint - see [Configuring App Services](#configuring-app-services).

## Setup

```bash
cd brewpos
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env
# edit .env: CB_CONN_STRING / CB_USERNAME / CB_PASSWORD from Capella's
# "Connect" tab and the DB credential you created above

python scripts/setup_capella.py    # creates the `pos` scope/collections + indexes
python scripts/seed_data.py        # loads data/samples/*.json
```

Both scripts are safe to re-run. Optionally pad out the order history so
the manager dashboard and KDS screens have more to show:

```bash
python scripts/generate_orders.py --count 30
```

This calls the same `order_service.create_order()` the admin scripts share,
so every generated order gets correct pricing, station routing, an
audit-trail event, and an inventory decrement - and each is randomly walked
partway through its lifecycle (some left `PAID`, some `IN_PREPARATION`,
`READY`, `COMPLETED`, or `CANCELLED`).

> **Note on the `couchbase` package**: it wraps the C++ SDK and builds a
> native extension on install. On macOS you'll need Xcode Command Line
> Tools (`xcode-select --install`); on Linux, `cmake` + a C++ compiler.
> See [Troubleshooting](#troubleshooting) if `pip install` fails there.

Next, stand up Edge Server itself and give it a credential of its own on
Capella:

```bash
cd edge-server
docker compose up -d                                 # Edge Server + Caddy CORS/HTTPS proxy
cd ..
python scripts/create_edge_server_upstream_user.py    # grants Edge Server's own credential on Capella
```

`edge-server/etc/users.json` ships with one local-device credential per
role (`register-1`, `kds-1`, `pickup-1`, `manager-1`, `label-1`) - see
[webapp/README.md](webapp/README.md) for the actual passwords and
[docs/stories/edge-demo-release/04-define-local-device-rbac.md](docs/stories/edge-demo-release/04-define-local-device-rbac.md)
for how that file works and what each role can touch.

## Configuring App Services

This is what gives Edge Server something to sync from -
**[sync-gateway/app-services-setup.md](sync-gateway/app-services-setup.md)**
covers it in full, step by step (one `pos` App Endpoint, the channel/role
table, and how to verify it's connected). Short version:

```bash
# in .env, after following the setup doc above:
APP_SERVICES_BASE_URL=wss://<app-id>.apps.cloud.couchbase.com:4984
EDGE_SERVER_UPSTREAM_USERNAME=store-10492-edge
EDGE_SERVER_UPSTREAM_PASSWORD=...
```

This App Endpoint's CORS setting doesn't need to be enabled - the browser
never talks to App Services directly in this app, only Edge Server does
(server-to-server, not subject to browser CORS at all).

## Running the app

```bash
cd edge-server
docker compose up -d       # if not already running - see Setup above

cd ../webapp
npm install                # first time only
npm run dev                # http://localhost:5173
```

Open `http://localhost:5173` - there's a single URL, not one per role.
First load shows a device-setup screen: enter Edge Server's host/port
(defaults to `localhost` / `8443`) and a role credential, and that
browser tab becomes that role for the session. Open more tabs (a fresh
tab, not "Duplicate Tab") to run several roles side by side from one
laptop.

**Device credentials** (from `edge-server/etc/users.json`):

| Role | Username | Password |
|---|---|---|
| Register | `register-1` | `Register2026!` |
| KDS - Espresso Bar | `kds-1` | `Kds2026!` |
| KDS - Warming Station | `kds-1` | `Kds2026!` |
| Pickup Board | `pickup-1` | `Pickup2026!` |
| Manager Dashboard | `manager-1` | `Manager2026!` |
| Label Station | `label-1` | `LabelStation2026!` |

Full details and known gotchas: **[webapp/README.md](webapp/README.md)**.

**First time on this machine**: Edge Server's proxy uses a self-signed
certificate (needed to unlock HTTP/2 - see
`edge-server/README.md`'s "CORS: Edge Server has none" section for why),
and the browser won't trust it automatically - a background `fetch()`
call can't trigger the usual "proceed anyway?" prompt the way a page
navigation can, so it just fails silently instead. Two ways to fix it,
pick one:
1. Chrome: visit `chrome://flags/#allow-insecure-localhost`, set it to
   **Enabled**, click **Relaunch**. Trusts self-signed localhost certs
   permanently.
2. Any browser: open `https://localhost:8443` directly in a new tab and
   click through the warning (Chrome: **Advanced** → **Proceed to
   localhost (unsafe)**; Safari: **Show Details** → **visit this
   website**) - you should see `{"status":401,"error":"Unauthorized"}`,
   confirming the exception is in place. Re-prompts each browser session,
   unlike option 1.

## Guided demo script

Verified live end-to-end - see
[docs/stories/edge-demo-release/08-end-to-end-demo-script-and-offline-resilience.md](docs/stories/edge-demo-release/08-end-to-end-demo-script-and-offline-resilience.md)
for the full writeup including timing notes.

1. Open `webapp/` in several tabs, one per role (Register, both KDS
   views, Pickup, Manager, Label Station) - each onboarded per
   [Running the app](#running-the-app).
2. On Register, add a drink (try customizing milk + an extra shot) and a
   food item to the cart, then **Submit Order**.
3. Watch it appear **live, no page refresh**, on the **Label Station**
   view within a couple of seconds - Edge Server's SSE changes-feed drives
   this, not a browser-local database. **It won't show up on KDS yet** -
   that's deliberate: KDS waits for its item's label to be acknowledged
   printed before it appears, so the ticket never jumps ahead of the label
   going on the cup.
4. Tap **Acknowledge Printed** on that item in Label Station - watch it
   appear live on the matching KDS view right after. Click **Start** then
   **Mark Ready** there. Once every item on the order is ready, the order
   flips to `READY` and appears on **Pickup**.
5. Click **Mark Picked Up**. Check **Manager** - the order now counts
   toward today's revenue and completed-order total.
6. **The offline-resilience moment** - the actual point of Edge Server:
   stop just Edge Server's upstream replication (`GET /_replicate` for
   the task id, then `DELETE /_replicate/{id}` - needs an admin-role
   Edge Server credential, see the story doc's note on minting a
   throwaway one) and confirm the *whole store* keeps working - Register
   can still place a new order, KDS/Label/Pickup can still act on it, all
   through Edge Server's local database with zero cloud connectivity.
   Resume replication (`POST /_replicate` with the same body) and watch
   every write made during the outage flush upstream automatically.
7. To keep screens busy without manually placing every order:
   ```bash
   python scripts/simulate_traffic.py --auto-advance
   ```
   Tune stage timing with `--start-delay` / `--prep-delay` /
   `--pickup-delay`. This writes via the Server SDK admin path directly to
   Capella, same as `generate_orders.py` - Edge Server pulls it down like
   any other upstream write, and you'll see it show up live in whichever
   `webapp/` tabs are open.

## Project layout

```
brewpos/
├── webapp/                     The live app - React (Vite), Edge Server REST/SSE
│   ├── src/edge/                 client.js, query.js (+ useLiveQuery), writes.js,
│   │                              ids.js, orderLogic.js - no Couchbase Lite at all
│   ├── src/onboarding/           first-launch device/role setup screen
│   ├── src/views/                Register, Kds, Pickup, Manager, Label
│   └── README.md                 full run instructions + demo credentials
├── edge-server/                 Edge Server (Docker) + its CORS/HTTPS Caddy proxy
│   ├── docker-compose.yml, Caddyfile
│   └── etc/{config.json,users.json}   local schema + per-role local RBAC
├── app/                         Server SDK backing for scripts/ (config, connection,
│                                 repositories, order lifecycle logic)
├── data/samples/                One JSON file per collection, ready to seed
├── scripts/                     setup_capella / seed_data / generate_orders /
│                                 simulate_traffic (Server SDK admin tooling)
│                                 + assign_app_service_channels.py,
│                                   create_edge_server_upstream_user.py (App Services Admin API)
├── sync-gateway/                sync-functions.js + App Services setup guide
├── docs/data-model.md           Full schema, ER diagram, sample docs, indexes
├── docs/edge-server-design.md   Edge Server product research + reference architecture
└── docs/stories/edge-demo-release/   The epic's story-by-story build log
```

## Extending the demo

- **Add a station** (e.g. a blender/cold-bar station separate from
  espresso): `station` is a free-form string on `menu_items` and order
  line items - add the value, a matching KDS role in
  `webapp/src/edge/config.js`'s `ROLES` + a route case in `App.jsx`, and a
  channel in `sync-functions.js` + a local `access` grant in
  `edge-server/etc/users.json`. No schema migration needed.
- **Add loyalty point accrual**: `webapp/src/edge/orderLogic.js`'s
  `completeOrder()` is the natural hook - add stars to
  `customers.loyalty.starsBalance` there (and save the customer doc via
  `webapp/src/edge/writes.js`).
- **Add a second store's full menu variation**: `menu_items` doesn't
  currently vary by store; if you want that, add a `storeId` (or
  `availableAtStores`) field and filter accordingly in `Register.jsx`'s
  menu query. Note this Edge Server instance's upstream credential is
  scoped to store `10492` only - a second store would need its own Edge
  Server instance/credential to actually sync.
- **Real thermal-printer integration**: Label Station's "Simulate Print"
  (`webapp/src/views/Label.jsx`) is render/log-only by design - a distinct,
  hardware-dependent effort, out of scope for this repo.

## Troubleshooting

- **`pip install` fails building `couchbase`**: install build
  prerequisites first - macOS: `xcode-select --install`; Debian/Ubuntu:
  `sudo apt-get install cmake build-essential`. Then retry. (This only
  affects the admin scripts' dependencies, not the live app.)
- **`setup_capella.py` exits saying the bucket wasn't found**: create the
  `brew` bucket in the Capella UI first (see
  [Prerequisites](#prerequisites)) - the SDK can create scopes/collections
  but not the bucket itself on Capella.
- **Connection hangs / times out (admin scripts)**: check Settings →
  Allowed IP Addresses on the cluster includes your current IP, and that
  `CB_CONN_STRING` is the `couchbases://...` string from the cluster's
  Connect tab (note the `s` - Capella requires TLS).
- **N1QL queries return nothing right after `setup_capella.py`**: index
  builds are asynchronous; give it 10-20 seconds on a fresh cluster
  before running `seed_data.py`.
- **`webapp/` requests fail / hang / never update live**: almost always
  one of two things - (1) the browser hasn't trusted Edge Server's
  self-signed cert yet, see [Running the app](#running-the-app); or (2)
  a tab's stored config still points at a stale host/port (use "Reset
  device" in the topbar and re-onboard). Make sure you're on
  `https://localhost:8443`, not plain HTTP - HTTP/1.1 caps a browser at 6
  connections per origin, which several roles' live views (each holding an
  SSE connection open) can exhaust for real - see
  `edge-server/README.md`'s CORS section.
- **`docker compose exec edge-server ...` / Edge Server won't start after
  editing `config.json`/`users.json`**: restart the container - hot-reload
  was never confirmed to exist, restart is what's verified working
  (`docker compose restart edge-server`, from `edge-server/`).
- **A local Edge Server write 403s**: check
  `edge-server/etc/users.json` actually grants that role `write` (not just
  `read`) on that collection - access is collection-level, not
  channel-level, and it's easy to assume a grant is there without
  checking. See
  `docs/stories/edge-demo-release/04-define-local-device-rbac.md`.
- **Edge Server itself never receives new documents from Capella**: check
  `docker compose logs edge-server` for `401`/`403` on the `replications`
  entry - usually `store-10492-edge`'s channel grant on the `pos` App
  Endpoint is missing something (`python scripts/create_edge_server_upstream_user.py`
  sets it in one go) or the endpoint's Import Filter isn't enabled on the
  collection that document belongs to (see the setup doc §2 step 8).
- **`create_edge_server_upstream_user.py` / `assign_app_service_channels.py`
  can't connect**: your current IP probably isn't in the App Service's
  Settings > Allowed IP list yet - required for the Admin API these
  scripts call, separate from the Allowed IP list on the Capella *cluster*
  itself. (A 401 `"Login required"` instead means it's reaching the API
  fine but the Basic Auth credential is wrong.)
- **A query returns nested/wrapped rows** (e.g. `{"m": {...}}` instead of
  a flat object): `SELECT alias.* FROM _ AS alias` nests the whole row
  under `alias` in Edge Server's SQL++ engine, confirmed empirically -
  list fields explicitly instead. Every query in `webapp/src/views/*.jsx`
  already does this; if you add a new one, follow the same pattern.
