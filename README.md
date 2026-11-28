# Brew POS Demo (Couchbase Capella + Edge Server + React)

> **▶ [Watch the 7.5-minute narrated pitch](https://d2jarffw44g5s0.cloudfront.net/)**: why a store's
> point of sale must keep working when the internet drops, the architecture, and a live outage demo.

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

[![Orders placed on the Register appearing live on the Espresso KDS, Warming Station KDS, Label Station, and Pickup Board, then the store keeps working while the Capella App Endpoint is paused and catches up once it is resumed. Click to watch the narrated pitch.](docs/media/pos-demo-preview.gif)](https://d2jarffw44g5s0.cloudfront.net/)

An order goes in on the Register and shows up live on the Espresso and
Warming Station KDS screens, the Label Station, and the Pickup Board -
no refresh, no polling. Midway through, the Capella App Endpoint is paused
to simulate a lost WAN link: the store keeps taking and fulfilling orders
against its Edge Server, and everything syncs to Capella once the endpoint
is resumed. (Shown at 2x speed.)

**▶ [Watch the narrated pitch](https://d2jarffw44g5s0.cloudfront.net/)** (7.5 min): why in-store point
of sale must keep working without the internet, an architecture walkthrough, and this demo explained
screen by screen. Script: [docs/pitch.md](docs/pitch.md) · source: [pitch/](pitch/) ·
re-render with `make pitch-video`, publish with `make publish-pitch`.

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

BrewPOS is an **edge-first** system. Every store runs its own Couchbase
Edge Server, which serves all of the store's devices over the local
network and syncs with Couchbase Capella in the background. The devices
never talk to the cloud directly, so the store keeps taking and
fulfilling orders when its internet link drops.

### System overview

<p align="center">
  <img src="docs/media/architecture.svg" alt="BrewPOS architecture: Couchbase Capella (App Services and the cluster) at the top syncs two-way with each store's Couchbase Edge Server. In store 10492, six devices (Register, Label Station, two KDS screens, Pickup Board, Manager) reach Edge Server through a Caddy HTTPS proxy. Other stores run their own Edge Servers and sync only their own channels." width="100%">
</p>

Reading from the top:

- **Capella** is the system of record for every store. **App Services**
  sorts each document into channels with the sync functions, and the
  **cluster** stores everything.
- **Replication** runs continuously in both directions between App
  Services and the store's **Edge Server**, limited to store 10492's
  channels. When the link drops, changes queue up and sync when it's back.
- **In the store**, every device reaches Edge Server through the **Caddy
  proxy** on the local network, so the store doesn't need the cloud to
  operate.
- **Other stores** each run their own Edge Server and receive only their
  own data.
- **Admin tooling** works on the cluster directly and is never on the
  live path.

### Components

| Layer | Component | Technology | Responsibility |
|---|---|---|---|
| Device | **Web app** (`webapp/`) | React 19, Vite | One single-page app for all six roles. Each browser tab signs in as a device role and reads, queries and writes through Edge Server's REST API. Live updates come from Edge Server's Server-Sent Events changes feed, with no polling |
| Store | **Proxy** (`edge-server/Caddyfile`) | Caddy 2 | Adds the CORS headers Edge Server doesn't send, and terminates HTTPS so browsers use HTTP/2. Under HTTP/1.1, the open live feeds across tabs would exhaust the browser's 6 connections per host |
| Store | **Edge Server** (`edge-server/`) | Couchbase Edge Server, Docker | The store's local database and API. Enforces per-device read/write access on each collection (`users.json`) and replicates with Capella whenever the link is up |
| Cloud | **App Services** (`sync-gateway/`) | Capella App Services | The sync gateway between stores and the cloud. Sync functions put every document in channels (per store, per station, per customer), so each store receives only its own data |
| Cloud | **Cluster** | Capella, bucket `brew` | The system of record for all stores. 8 collections in one scope (see [Data model](#data-model)) |
| Ops | **Admin tooling** (`scripts/`, `app/`, `Makefile`) | Python, Couchbase Server SDK | Provisions collections and indexes, seeds reference data, generates order history and live traffic, and checks connections. Never on the live request path |

### Order flow

A single order moves through every role. Each step is a local write to
Edge Server, which the other screens see within a second through the
changes feed. Replication to Capella runs independently in the background.

```mermaid
sequenceDiagram
    autonumber
    participant R as Register
    participant L as Label Station
    participant K as KDS
    participant P as Pickup
    participant E as Edge Server
    participant C as Capella

    R->>E: create order (PAID) + status event, decrement stock
    E-->>L: changes feed: new line items
    L->>E: "label printed" event per item
    E-->>K: changes feed: item ready to make
    K->>E: item IN_PREPARATION → READY
    Note over E: last item READY → order READY
    E-->>P: changes feed: order ready
    P->>E: order COMPLETED
    E-)C: replicate every change (asynchronous, resumes after an outage)
```

Every status change also writes an `order_status_events` document, so
each order carries a complete audit trail.

### Design decisions

- **Devices go through Edge Server, never straight to the cloud.** The
  store stays fully operational offline: `make offline` cuts the Capella
  link live, the store keeps working, and `make online` flushes the backlog.
  It's also a hard constraint, because Couchbase Lite for JavaScript can't
  connect to Edge Server. So the browser uses plain REST and SSE
  (`webapp/src/edge/`) and has no embedded database.
- **Two layers of access control.** In the cloud, App Services channels
  decide *which documents* reach a store: Edge Server signs in as
  `store-10492-edge` and receives only store 10492's channels. In the
  store, Edge Server's `users.json` decides *which collections* each
  device can read or write, for example Label Station can only read
  orders and add status events. Edge Server has no channel-level access
  for devices, so each KDS screen filters to its own station itself.
- **One scope, one App Endpoint, one replication.** All 8 collections live
  in scope `pos`. App Services ties one App Endpoint to one scope, so
  this keeps the cloud setup and Edge Server's `config.json` to a single
  entry each.
- **Ordering is enforced by the data.** A KDS shows an item only after
  Label Station has recorded its label as printed, so a drink is never
  made before its cup is labelled. No coordinator service is needed.
- **Static assets stay out of the database.** Menu photos are served from
  `webapp/public/menu/`, and documents hold only the path, so replication
  carries data, not images.
- **Admin tooling is separate from the runtime.** The Python Server SDK
  scripts provision and seed Capella. Neither the web app nor Edge
  Server depends on them.

### Credentials and trust boundaries

| Who | Signs in to | As | Defined in |
|---|---|---|---|
| Each device (browser tab) | Edge Server, through the proxy | `register-1`, `kds-1`, `pickup-1`, `manager-1`, `label-1` | `edge-server/etc/users.json` (generated, gitignored) |
| Edge Server | App Services `pos` endpoint | `store-10492-edge` (store 10492's channels only) | `.env` → `edge-server/etc/config.json` |
| Operators (`make offline`, readiness check) | Edge Server admin API | local `admin` | `.env` (`EDGE_SERVER_ADMIN_PASSWORD`) |
| Admin scripts | Capella cluster | database credential (`CB_*`) | `.env` |
| Admin scripts | App Services Admin API | `APP_SERVICES_ADMIN_*` | `.env` |

All secrets live in `.env` or in files generated from it, and all of them
are gitignored.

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

### Menu images

Each `menu_item` has an `image` field holding a path, e.g.
`"image": "/menu/DRINK_001.webp"`. The photos themselves are committed in
[`webapp/public/menu/`](webapp/public/menu/) (24 files, 384×384 WebP, about
350 KB in total), and Vite serves that folder as is. Only the path goes
into Couchbase, so documents stay small and Edge Server never replicates
image bytes. An item without an `image` falls back to a coloured tile with
its name.

The photos were generated locally with Z-Image-Turbo (Apache 2.0) through
[mflux](https://github.com/filipstrand/mflux), with one prompt per item in
`scripts/generate_menu_images.py`. To regenerate them (Apple Silicon only):

```bash
make images                  # only items without a photo
make images ONLY=FOOD_106    # redo specific items (comma-separated)
make images FORCE=1          # redo all of them (~20 min)
make seed                    # push any new `image` fields to Capella
```

The first run creates `.venv-images` and needs the model (~6 GB): it
reuses `~/.cache/instock-models/z-image-turbo-q4` if it's there,
otherwise see the script's docstring for the one-time `mflux-save` step.

## Prerequisites

- **Docker** (for Edge Server + its CORS/HTTPS proxy).
- **Node.js 20+** and npm (for `webapp/`).
- **Python 3.10+** (for the admin scripts only - not the live app).
- **`make`** (preinstalled on macOS/Linux). Every target has a manual
  equivalent - see [Manual steps](#manual-steps).
- A Couchbase Capella cluster (a free trial cluster is enough) with:
  1. A bucket named `brew` (Databases → your cluster → Buckets →
     Create Bucket - Capella ties bucket creation to storage/pricing
     settings, so this one step has to happen in the UI).
  2. A database credential (Settings → Database Access) with read/write
     on that bucket, for the admin scripts.
  3. Your machine's IP allowed (Settings → Allowed IP Addresses), or
     "Allow Access from Anywhere" for a throwaway demo cluster.
  4. **Capella App Services** created on that cluster (step 3 below sets
     up its `pos` App Endpoint).
- *Optional, only to regenerate the menu photos:* an Apple Silicon Mac
  with Python 3.11 - see `make images`. The photos are already committed.

No Capella API key is needed anywhere.

## Setup

First time only. Each step says what "done" looks like before you move on.

### 1. Configure `.env`

```bash
cd brewpos
cp .env.example .env
```

Fill in `CB_CONN_STRING`, `CB_USERNAME`, `CB_PASSWORD` (Capella → your
cluster → **Connect** tab, and the DB credential from Prerequisites).
Leave the rest for now.

### 2. Create the collections and load the sample data

```bash
make bootstrap    # .venv + Python deps + `pos` scope, 8 collections, indexes + seed data
```

`make bootstrap` waits 20 seconds for the index builds before seeding;
raise it on a slow cluster with `make bootstrap INDEX_WAIT=40`.

**Done when** it ends with `Done. N documents upserted.`

### 3. Set up the `pos` App Endpoint in Capella

Follow **[sync-gateway/app-services-setup.md](sync-gateway/app-services-setup.md)**
§2. In short, in Capella → App Services:

1. Create an App Endpoint named exactly **`pos`** on bucket `brew`, scope
   `pos`, with all 8 collections linked.
2. Paste each collection's **Access Control** function from
   `sync-gateway/sync-functions.js` - `make sync-deploy` walks you through
   the 8 of them, copying each one to your clipboard in turn.
3. Enable the **Import Filter** on all 8 collections, with
   `function (doc) { return true; }`.
4. Add your IP under the App Service's **Settings → Allowed IP Addresses**.
5. Put the endpoint URL and your App Services credentials in `.env`
   (setup doc §4). The admin credential is what step 4 uses to create
   Edge Server's App User through the Admin API; leave
   `APP_SERVICES_ADMIN_*` blank if it's the same as `APP_SERVICES_*`.
   ```bash
   APP_SERVICES_BASE_URL=wss://<app-id>.apps.cloud.couchbase.com:4984   # no /pos on the end
   APP_SERVICES_USERNAME=...
   APP_SERVICES_PASSWORD=...
   APP_SERVICES_ADMIN_USERNAME=...
   APP_SERVICES_ADMIN_PASSWORD=...
   ```

### 4. Create Edge Server's config and its Capella user

```bash
make edge-config
```

This writes the gitignored `edge-server/etc/config.json` + `users.json`,
and fills `EDGE_SERVER_UPSTREAM_USERNAME` (`store-10492-edge`),
`EDGE_SERVER_UPSTREAM_PASSWORD` and `EDGE_SERVER_ADMIN_PASSWORD` in `.env`
if they're blank. Now create that store user on Capella with the same
password - either:

```bash
.venv/bin/python scripts/create_edge_server_upstream_user.py
```

or by hand in the `pos` App Endpoint → **App Users** (channels listed in
the setup doc §3). If you change the password in `.env` later, run
`make edge-config FORCE=1` so Edge Server picks it up.

### 5. Check every connection

```bash
make test
```

**Done when** every line is `OK` (blank optional credentials show `SKIP`).
See [What `make test` checks](#what-make-test-checks) if one fails.

### 6. Re-channel the existing documents

The seed data in step 2 went in before the sync functions existed, so
those documents are still in the default channels. In Capella → App
Services → `pos` App Endpoint, run **Resync** (take the endpoint offline,
Resync, bring it back online), then:

```bash
make sync    # checks all 8 sync functions, restarts Edge Server if it's running
```

**Done when** it shows a ✓ for all 8 collections. (Re-running `make seed`
does *not* replace the Resync: App Services skips writes whose content
hasn't changed.)

### 7. Pull the Docker images

```bash
make edge-pull    # couchbase/edge-server + caddy; re-run any time to update
```

Setup is done - go to [Running the app](#running-the-app).

### Make targets

| Target | What it does |
|---|---|
| `make dev` | **Start the demo**: Edge Server + proxy, `npm install` if needed, a readiness check, then the web app on http://localhost:5173 |
| `make test` | Check every connection in `.env` and list the ones that fail |
| `make bootstrap` | `install` + `setup` + index wait + `seed` |
| `make install` | Create `.venv` and install `requirements.txt` |
| `make setup` | Create the `pos` scope, its 8 collections and indexes |
| `make seed` | Load `data/samples/*.json` into Capella (safe to re-run) |
| `make orders` | Generate extra order history, 30 by default (`make orders COUNT=100`) |
| `make sync-deploy` | Walk through pasting `sync-gateway/sync-functions.js` into the 8 collections in the Capella UI, one function on the clipboard at a time. If you have a `CAPELLA_API_KEY` in `.env`, it uploads them through the Capella Management API instead |
| `make sync` | Check all 8 sync functions, then restart Edge Server if it's running. Existing documents need a **Resync** in Capella first (setup step 6) |
| `make edge-config` | Generate `edge-server/etc/config.json` + `users.json` from `.env`, filling blank Edge Server passwords. `FORCE=1` overwrites existing files |
| `make edge-pull` | Pull the latest `couchbase/edge-server` and `caddy` images |
| `make edge-up` / `edge-down` / `edge-logs` | Start / stop / follow the logs of Edge Server + its HTTPS proxy |
| `make offline` / `make online` | Demo: cut / restore Edge Server's link to Capella (see the [Guided demo script](#guided-demo-script)) |
| `make images` | Regenerate the menu photos locally - see [Menu images](#menu-images) |
| `make clean` | Remove `.venv` and `.venv-images` |
| `make help` | List all targets |

Targets run scripts through `.venv/bin/python`, so there's no need to
activate the virtualenv. All of them are safe to re-run.

### What `make test` checks

Each check prints OK / FAIL / SKIP and the username it used:

- **Capella cluster** (`CB_*`): connects with the SDK, then confirms the
  `CB_BUCKET` bucket exists and whether the `pos` scope is there yet.
- **App Services** (`APP_SERVICES_*`): the `pos` App Endpoint on port 4984.
- **App Services Admin API**: port 4985, with `APP_SERVICES_ADMIN_*`, or
  the `APP_SERVICES_*` login when those are blank.
- **Edge Server upstream user** (`EDGE_SERVER_UPSTREAM_*`): the same
  endpoint, logged in as the store's Edge Server user.

An empty-body 403 almost always means your IP isn't in the App Service's
Allowed IP Addresses - the script says so. It exits non-zero and prints
"Not working: ..." if anything fails.

### Manual steps

The same setup without `make`:

```bash
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python scripts/setup_capella.py                  # step 2: scope, collections, indexes
python scripts/seed_data.py                      #         sample data
python scripts/generate_edge_config.py           # step 4: Edge Server config.json + users.json
python scripts/create_edge_server_upstream_user.py
python scripts/test_connections.py               # step 5
python scripts/verify_sync_function.py           # step 6, after the Resync
docker compose -f edge-server/docker-compose.yml up -d
cd webapp && npm install && npm run dev
```

`scripts/generate_orders.py --count 30` pads out the order history (some
orders left `PAID`, some `IN_PREPARATION`, `READY`, `COMPLETED` or
`CANCELLED`) using the same `order_service.create_order()` the other
admin scripts share.

> **Note on the `couchbase` package**: it wraps the C++ SDK and builds a
> native extension on install. On macOS you'll need Xcode Command Line
> Tools (`xcode-select --install`); on Linux, `cmake` + a C++ compiler.

## Configuring App Services

**[sync-gateway/app-services-setup.md](sync-gateway/app-services-setup.md)**
covers it in full: the `pos` App Endpoint, sync functions, Import
Filters, the App Users, the channel/role table, and how to verify it's
connected. Setup steps 3-6 above are the short version.

This App Endpoint doesn't need CORS enabled - the browser never talks to
App Services directly, only Edge Server does (server-to-server).

## Running the app

```bash
make dev
```

This starts Edge Server and its HTTPS proxy, checks the Capella sync is
healthy and how many documents each collection holds, then runs the web
app. **Ctrl-C** stops the web app; Edge Server keeps running until
`make edge-down`.

Then, in the browser:

1. **Trust the proxy's certificate** - each time you start a new browser
   session. Open https://localhost:8443, click through the warning
   (Chrome: **Advanced → Proceed to localhost (unsafe)**; Safari: **Show
   Details → visit this website**). If it then asks for a username and
   password, sign in with any device login below - you'll see Edge
   Server's `{"couchdb":"Welcome",...}` JSON. To skip this step for good
   in Chrome, enable `chrome://flags/#allow-insecure-localhost` and
   relaunch.
   *Why*: the proxy's certificate is self-signed (it's what unlocks
   HTTP/2 - see `edge-server/README.md`), and the app's background
   `fetch()` calls can't show the "proceed anyway?" prompt themselves, so
   without this they fail with **"Failed to fetch"**.
2. **Open http://localhost:5173**. The setup screen asks for Edge Server's
   host/port (keep `localhost` / `8443`), a role and its login:

| Role | Username | Password |
|---|---|---|
| Register | `register-1` | `Register2026!` |
| KDS - Espresso Bar | `kds-1` | `Kds2026!` |
| KDS - Warming Station | `kds-1` | `Kds2026!` |
| Pickup Board | `pickup-1` | `Pickup2026!` |
| Manager Dashboard | `manager-1` | `Manager2026!` |
| Label Station | `label-1` | `LabelStation2026!` |

3. **One tab per role**: open a *new* tab (not "Duplicate Tab") for each
   additional role. Each tab remembers its role until it's closed; **Reset
   device** in the top bar starts over.

These logins come from `edge-server/etc/users.json`, which `make
edge-config` generates (the `ROLES` table in
`scripts/generate_edge_config.py`). More detail:
**[webapp/README.md](webapp/README.md)**.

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
6. **The offline-resilience moment** - the actual point of Edge Server.
   Cut the store's link to Capella:
   ```bash
   make offline
   ```
   Only Edge Server's upstream replication stops - every tab still talks
   to Edge Server over the LAN. Place a new order on Register and walk it
   through Label, KDS and Pickup: the whole store keeps working with zero
   cloud connectivity. Then reconnect:
   ```bash
   make online
   ```
   Everything written during the outage flushes up to Capella
   automatically (check it in Capella's Data Tools).
7. To keep screens busy without placing every order by hand:
   ```bash
   .venv/bin/python scripts/simulate_traffic.py --auto-advance
   ```
   Tune stage timing with `--start-delay` / `--prep-delay` /
   `--pickup-delay`. This writes through the Server SDK straight to
   Capella, like `generate_orders.py` - Edge Server pulls it down like any
   other upstream write, and it shows up live in the open tabs.

## Project layout

```
brewpos/
├── webapp/                     The live app - React (Vite), Edge Server REST/SSE
│   ├── public/menu/              menu photos (<itemId>.webp), referenced by menu_items.image
│   ├── src/edge/                 client.js, query.js (+ useLiveQuery), writes.js,
│   │                              ids.js, orderLogic.js - no Couchbase Lite at all
│   ├── src/onboarding/           first-launch device/role setup screen
│   ├── src/views/                Register, Kds, Pickup, Manager, Label
│   └── README.md                 run instructions + demo credentials
├── edge-server/                 Edge Server (Docker) + its CORS/HTTPS Caddy proxy
│   ├── docker-compose.yml, Caddyfile
│   └── etc/config.example.json   template; config.json + users.json are generated
│                                  by `make edge-config` (gitignored - they hold secrets)
├── app/                         Server SDK backing for scripts/ (config, connection,
│                                 repositories, order lifecycle logic)
├── data/samples/                One JSON file per collection, ready to seed
├── scripts/
│   ├── setup_capella / seed_data / generate_orders / simulate_traffic   Server SDK admin tooling
│   ├── test_connections            `make test`
│   ├── generate_edge_config        `make edge-config`
│   ├── deploy_sync_functions       `make sync-deploy`
│   ├── verify_sync_function        `make sync`
│   ├── wait_for_edge               `make dev` readiness check
│   ├── edge_wan                    `make offline` / `make online`
│   ├── generate_menu_images        `make images`
│   └── create_edge_server_upstream_user, assign_app_service_channels   App Services Admin API
├── sync-gateway/                sync-functions.js + App Services setup guide
├── Makefile                     every target above - `make help` lists them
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

- **"Couldn't load the menu. Failed to fetch"** (or any screen stuck
  loading): the browser doesn't trust the proxy's certificate in this
  session - open https://localhost:8443, accept the warning, and reload
  the app ([Running the app](#running-the-app) step 1).
- **`make test` fails with "Unknown host" / DNS errors, or the menu is
  empty after a break**: free/trial Capella clusters pause when idle.
  Resume the cluster in Capella, wait a few minutes for DNS, re-run
  `make test`, then `docker restart brewpos-edge-server` so Edge Server
  drops its stale connection error.
- **`make dev` says "Edge Server has no data yet"**: the documents aren't
  in Edge Server's channels yet - run **Resync** on the `pos` App Endpoint
  and `make sync` ([Setup](#setup) step 6).
- **Edge Server's replication shows a `401`**: Edge Server's password in
  `edge-server/etc/config.json` doesn't match the `store-10492-edge` App
  User on Capella. Make them match in `.env`, then `make edge-config FORCE=1`
  and `docker restart brewpos-edge-server`.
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
- **Changes to `config.json`/`users.json` don't take effect**: restart the
  container (`docker restart brewpos-edge-server`) - Edge Server doesn't
  hot-reload them.
- **A local Edge Server write 403s**: check
  `edge-server/etc/users.json` actually grants that role `write` (not just
  `read`) on that collection - access is collection-level, not
  channel-level, and it's easy to assume a grant is there without
  checking. See
  `docs/stories/edge-demo-release/04-define-local-device-rbac.md`.
- **Edge Server itself never receives new documents from Capella**: check
  `make edge-logs` for `401`/`403` on the `replications`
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
