# Couchbase Edge Server: how it works, and a reference architecture for store-based POS

This is a from-first-principles look at **Couchbase Edge Server** - what it
is, how data actually flows through it, how clients connect to it - and then
a real-world reference architecture for a multi-store POS chain built on top
of it. This is topology/product research, independent of any specific
codebase. Grounded in Couchbase's official docs as of Aug 2026 (Edge Server
v1.1.0, GA'd March 2025).

## Contents

- [1. What Edge Server actually is](#1-what-edge-server-actually-is)
- [2. Data flow: Capella App Services → Edge Server](#2-data-flow-capella-app-services--edge-server)
- [3. Data flow: Edge Server → clients](#3-data-flow-edge-server--clients)
- [4. Correcting "no scopes/collections or channels"](#4-correcting-no-scopescollections-or-channels)
- [5. Reference architecture: a POS chain on Edge Server](#5-reference-architecture-a-pos-chain-on-edge-server)
- [6. Operational realities at fleet scale](#6-operational-realities-at-fleet-scale)
- [Sources](#sources)

## 1. What Edge Server actually is

Couchbase Edge Server is a **standalone, headless server built on Couchbase
Lite Core** - the same storage/query engine that powers Couchbase Lite on
mobile/desktop, just running unattended on a small box instead of embedded
in an app. It is not a cut-down Sync Gateway and not a cut-down Couchbase
Server; it's a third thing, purpose-built to sit physically at a location
(a store, a factory floor, a vehicle, a vessel) and be the thing local
devices talk to.

**Footprint**: ~10 MB binary, typically **under 50 MB RAM** - small enough
for a Raspberry-Pi-class box, not just a rack server. This is the whole
point of it existing as a separate product from Sync Gateway, which
normally runs in front of a full Couchbase Server bucket and needs
meaningfully more compute/memory/disk.

**Storage**: one or more local databases, each a `.cblite2` file (the same
on-disk format Couchbase Lite itself uses) - optionally encrypted with a
password or a 64-character hex AES-256 key. Inside a database, data is
organized exactly like modern Couchbase Server: **scopes and collections**.
A document is addressed by a *keyspace*: `database.scope.collection`
(defaults can be omitted - `database` alone means the default scope/default
collection). Each collection can define its own SQL++ indexes.

**Correction (confirmed against the live docs, Aug 2026): one REST surface,
not two.** An earlier pass of this doc modeled Edge Server on Sync
Gateway's public/admin port split and guessed a separate admin port with
`/{db}/_user`/`/{db}/_role` endpoints. That's wrong for Edge Server as it
actually ships:

| Surface | Port | Who talks to it | What it does |
|---|---|---|---|
| **REST API** (the only one) | `interface` in config, defaults to `0.0.0.0:59840` if unset | Any HTTP client, plus the WebSocket upgrade native Couchbase Lite clients use | Document CRUD (incl. bulk + sub-document), named + optional ad-hoc SQL++ queries, changes feed (normal/longpoll/continuous/SSE, filterable by channel/doc-id), replication management (`POST/GET/DELETE /_replicate`), server/db metadata |

**There is no REST endpoint for user/role management at all.** Instead,
users and roles live in a separate JSON file - the top-level `users` config
key is a **path to that file**, not an object inline. Two ways to author
it:
1. **Hand-edit the JSON file directly** - the only way to grant a custom
   per-collection `read`/`write` access (see §3c below - this is
   collection-level, not channel-level, corrected there from an earlier
   assumption).
2. **`couchbase-edge-server --add-user [--create] <userfile> <username>
   [--password PASSWORD] [--role admin|replicate]`** - a one-off CLI
   invocation (not an HTTP call) that adds/updates a flat user in that same
   file. Its `--role` flag only knows two **built-in** roles (`admin` -
   full REST access; `replicate` - replication only) - it can't grant a
   custom collection-scoped role like the one §3c needs, so it's a
   convenience for simple cases, not a replacement for hand-editing the
   file.

This directly resolves part of §3c's "open gap" below: it's not that the
docs are silent on *how* local users/roles get authored - they're
explicit, it's a file. What's still genuinely unspecified is the
production *workflow* around that file (who templates/deploys/rotates it
per store) - kept as an open question below, now scoped more precisely.

**One replication engine, three relationships.** Edge Server has a single
`replications` mechanism (configured in its config file's `replications`
array, or ad hoc via `POST /_replicate`) that's reused for three physically
different links:

1. **Upstream** - Edge Server ↔ Sync Gateway / Capella App Services (§2 below)
2. **Lateral** - Edge Server ↔ Edge Server, for primary-backup HA or
   multi-hub fan-out between edge sites
3. **Downstream** - Edge Server ↔ native Couchbase Lite clients (§3 below),
   configured per-database via `enable_client_sync` rather than an entry in
   `replications`, since here Edge Server is the **passive/listening**
   side - the same role Sync Gateway plays for an ordinary CBL app today.

**Security primitives**: TLS on the listener (`https.tls_cert_path` /
`tls_key_path`), optional **mTLS** with the client certificate's Common Name
mapped straight to a username, Basic auth, session cookies, and OIDC tokens
on outbound replications; Basic auth or client certs on inbound REST/CBL
connections (`enable_anonymous_users` exists for unauthenticated access,
default off).

## 2. Data flow: Capella App Services → Edge Server

This is just a `replications` entry where `target` is the App
Services/Sync Gateway `wss://` endpoint for a given scope, and `source` is
the local database name:

```json5
{
  source: "store",
  target: "wss://<app-id>.apps.cloud.couchbase.com:4984/operations",
  bidirectional: true,
  continuous: true,
  collections: {
    "operations.orders": { channels: ["store-10492", "store-10492-espresso", "store-10492-warming"] },
    "operations.order_status_events": { channels: ["store-10492"] }
  },
  auth: { user: "store-10492-edge", password: "…" }
}
```

- `collections` can be a plain array (replicate the whole collection) or an
  **object keyed by collection, each with its own `channels` and/or
  `doc_ids` filter** - so one Edge Server instance only pulls (and only
  pushes) the slice of the cloud dataset it's actually entitled to, using
  the exact same channel-routing model App Services/Sync Gateway already
  enforces server-side. A store's Edge Server never has to download another
  store's data to begin with; it isn't just filtered client-side.
- **Direction is per-relationship, not fixed.** Reference/catalog-style data
  (menu, pricing, employee roster) is naturally **pull-mostly**; operational
  writes generated at the store (orders, status events, stock decrements)
  are naturally **push-mostly**. `bidirectional: true` plus channel scoping
  is what makes both flow correctly through the same link.
- **First connect vs. steady state**: on first connect, Edge Server does an
  initial catch-up pull of everything currently in-scope for its granted
  channels; after that it's a continuous, auto-reconnecting WebSocket
  replication - same reconnect/retry behavior Sync Gateway↔CBL already has.
- **One App Endpoint = one scope, still.** Capella App Services ties an App
  Endpoint to exactly one scope (unchanged from today's product behavior),
  so an Edge Server that needs data from N scopes needs N `replications`
  entries against N endpoint URLs - the same 1-replicator-per-scope shape a
  direct CBL↔App Services connection has today, just relocated from every
  device onto one box per store.
- **Auth is one credential per store**, not one per device - the Edge
  Server authenticates to each App Endpoint as itself.

## 3. Data flow: Edge Server → clients

Two distinct client populations, both served by the same running Edge
Server instance:

**3a. Native Couchbase Lite clients** (the only supported mobile/desktop-app
sync path - see the callout below). The local database's
`enable_client_sync` setting controls direction: `"push"` (clients may only
push), `"pull"` (clients may only pull, read-only), or `"bidirectional"` /
`true` (both). Edge Server is the **passive side** here - it listens, the
CBL app's `Replicator` initiates, pointed at the Edge Server's LAN
address+port over the same WebSocket-based replication protocol CBL already
speaks to Sync Gateway. Self-signed certs need to be pinned client-side the
same way they would against self-managed Sync Gateway.

> **Native-only, as of today.** Couchbase's own Couchbase Lite for
> JavaScript docs state directly: *"CBL-JS clients cannot connect to Edge
> Server, which is designed only for native Couchbase Lite platforms (C,
> Swift, Java, Android, .NET, Objective-C)."* Any browser-based or
> WASM-based client is out of scope for the downstream leg today - a
> real-world design has to assume every in-store screen that talks directly
> to Edge Server is a native app, not a web page. (The underlying
> replication protocol is the same one CBL-JS already uses against Sync
> Gateway/App Services, so this reads as a current SDK-support boundary
> rather than a protocol one - worth confirming directly with Couchbase if
> browser-based POS UI is a hard requirement, since this is a ~1-year-old,
> actively developed product.)
>
> **Where Flutter/Dart fits.** Not an officially-listed platform in that
> list above, but not a browser/WASM client either - the community `cbl`
> / `cbl_flutter` package on pub.dev wraps the real native Couchbase Lite C
> SDK via Dart FFI, so a Flutter app compiles down to the same native
> replication client as the Swift/Java/.NET SDKs, not a JS/WASM one. That
> makes it a plausible fit for Edge Server's downstream leg (§3), but it's
> a **community package, not an officially supported Couchbase SDK** -
> confirm its current maturity/maintenance status and test it directly
> against a real Edge Server instance before treating it as load-bearing;
> don't assume parity with the officially listed native SDKs.

**3b. Any plain HTTP client** - a receipt/kitchen printer bridge, a scale, a
legacy till, a self-checkout kiosk, literally anything that can make an
HTTPS request - talks to the same Public API used in §1: keyspace-addressed
CRUD, named/ad-hoc SQL++ queries, and a changes feed. No Couchbase Lite SDK
required at all for this population.

**3c. Access control - two independent RBAC layers, different grains.**
Everything above (3a native CBL, 3b plain HTTP) shares one access-control
model, but it's easy to conflate it with §2's auth and land on the wrong
mental model. They're two separate layers, checked at two different
points, and - confirmed hands-on building the reference implementation
this doc points to (`docs/stories/edge-demo-release/`, stories 1-4) - they
use **different primitives**, not the same one:

| | §2: cloud ↔ store | §3c: store ↔ device (this section) |
|---|---|---|
| Who authenticates | Edge Server itself, to Capella App Services | Each device (register, KDS, fulfillment station...), to Edge Server |
| Credential granularity | **One per store** (`store-10492-edge`) | **One per device** - Edge Server's own `users` file |
| Enforced where | Capella App Services, over the WAN | Edge Server, locally, zero network round-trip |
| Controls | Which of the chain's documents this store's Edge Server is allowed to hold at all | Which **collections**, and **read vs. write**, a device credential can touch |
| Primitive | Sync Gateway **channels** - document-level filtering, via the `replications` entry's `collections.<name>.channels` | **Collection-level `read`/`write` permissions** - confirmed there is no channel/document-level primitive locally at all |

**Correction (confirmed hands-on, Aug 2026):** an earlier pass of this doc
assumed local roles mirror Sync Gateway's `collection_access: { scope: {
collection: { admin_channels: [...] } } }` shape - a role narrowing
visibility down to a *subset of documents* within a collection, the same
way §2's channels do. **That's wrong for Edge Server's local layer.**
Confirmed two ways: (1) nothing named `collection_access`, `admin_channels`,
or `admin_roles` exists anywhere in the server binary (checked directly via
`strings`); (2) a user granted access to a collection sees **every**
document in it - tested directly by granting a user `read` on an orders
collection containing mixed line items and confirming the query returned
all of them, not a filtered subset. The real, confirmed mechanism:

```json
// users file (path referenced by config.json's top-level "users" key) -
// flat: every top-level key is a username directly, not nested under
// "users"/"roles" sub-keys.
{
  "register-1": {
    "password": "<bcrypt-hash>",
    "access": { "store.operations.orders": ["read", "write"] }
  },
  "fulfillment-1": {
    "password": "<bcrypt-hash>",
    "access": {
      "store.operations.orders": ["read"],
      "store.operations.order_status_events": ["read", "write"]
    }
  }
}
```
Requires `"enable_user_access_control": true` at the **top level** of
`config.json` (not nested under the database). The `access` map's keys are
the **full keyspace** (`database.scope.collection`), and only `"read"`/
`"write"` are valid permission strings - every channel-shaped or
CRUD-verb-shaped alternative tried (`pull`, `push`, `admin`, `create`,
`update`, `delete`, channel names) was rejected outright at startup.

A device is never granted cloud channels directly - it only ever talks to
the store's own Edge Server, which was already filtered by §2's layer. So
a device's local `access` grant can only narrow *within* what the store's
Edge Server already pulled - down to specific **collections**, not down to
a subset of documents within one. Continuing the `store-10492` example
from §2 - a register that should only ever write orders, and a
fulfillment-station device that should only ever read (never write)
orders, with read/write on the status-event audit trail: that's exactly
what the JSON example above shows, and it's as fine-grained as this layer
gets. If "only this station's items, not the whole store's orders" is a
real requirement, it has to be enforced **client-side**, in the querying
app's own query filter - Edge Server won't do it for you.

> **Gap #1 (workflow) still open; gap #2 resolved differently than
> expected.**
> 1. The *mechanism* for authoring local access (hand-edit the flat
>    `users` file; `--add-user` only handles two built-in roles,
>    `admin`/`replicate`, not custom `access` grants) is now fully
>    confirmed. What's **still** unconfirmed is the production *workflow*
>    around that file: §2's store-level credential is provisioned
>    centrally against Capella's real Admin API (this repo's own
>    `scripts/assign_app_service_channels.py` already automates that) -
>    nothing in Edge Server's docs says who or what is expected to
>    **author or rotate the local `users` file per store**. Worth
>    confirming directly with Couchbase before treating any one approach
>    (fleet-config templating, a manual per-box step, custom tooling) as
>    "the" supported path.
> 2. The local-write-channel-tagging question (how a locally-created
>    document gets scoped for downstream visibility) turned out to be the
>    wrong question - there's no local channel concept for it to answer.
>    The real equivalent question is simpler and already answered above:
>    a locally-created document is visible to any device with `read` on
>    that document's *collection*, full stop, regardless of what fields
>    the document itself carries.

## 4. Correcting "no scopes/collections or channels"

Worth addressing head-on, since it changes what a design has to work around.
Per the current official config schema and REST/Admin API docs (Edge Server
v1.1.0):

- **Scopes/collections: fully supported.** Keyspace addressing is
  `database.scope.collection`; the `collections` property on a database (or
  on a `replications` entry) is explicitly an array *or an object keyed by
  collection name*; default scope/collection can be omitted from the
  keyspace; each collection can carry its own SQL++ indexes.
- **Channels: fully supported for replication, not for local device
  access.** The `replications` entry's per-collection `channels` filter
  (§2) and the public changes-feed endpoint both accept channel filters
  directly, confirmed working exactly as documented. **What doesn't
  exist**: channel-scoped roles for local devices (§3c originally claimed
  this, mirroring Sync Gateway - corrected there after hands-on testing
  found no `admin_channels`/`collection_access` concept anywhere in the
  local `users` file or the binary itself). Local device access is
  collection-level `read`/`write` only - see §3c for the confirmed
  mechanism.

## 5. Reference architecture: a POS chain on Edge Server

The shape below is what "Edge Server in every store" looks like end to end
for a retail/restaurant POS chain, independent of any particular app's
current implementation.

```
   ┌─────────────────────────── STORE (×N stores) ────────────────────────────┐
   │                                                                          │
   │   Register       KDS(s)        Pickup board     Manager tablet          │
   │  (native CBL)   (native CBL)   (native CBL)     (native CBL)            │
   │        │              │              │                │                 │
   │        │   Kitchen printer / scale / self-checkout (plain REST, no CBL) │
   │        │              │              │                │        │        │
   │        ▼              ▼              ▼                ▼        ▼        │
   │  ┌────────────────────────────────────────────────────────────────┐    │
   │  │      Edge Server  (small edge box, ~10MB / <50MB RAM)          │    │
   │  │      - local .cblite2 db, this store's scopes/collections      │    │
   │  │      - local users: per-collection read/write access           │    │
   │  │        (register/KDS/pickup/manager each restricted to the     │    │
   │  │        collections/verbs they need - not channel-scoped, §3c)  │    │
   │  │      - optional 2nd Edge Server, edge-to-edge sync,            │    │
   │  │        primary-backup HA (flagship/high-volume stores)         │    │
   │  └───────────────────────────┬────────────────────────────────────┘    │
   └──────────────────────────────┼──────────────────────────────────────────┘
                                   │  1 credential/store, N `replications`
                                   │  entries (1 per scope), channel-filtered
                                   │  to *this store's* channels only
                                   ▼
                    Capella App Services (managed Sync Gateway)
                    - one App Endpoint per scope (unchanged product limit:
                      1 scope per endpoint)
                    - same channel design already routes per-store,
                      per-station data - Edge Server just consumes it
                    - source of truth: Capella Server bucket
                                   │
                                   ▼
              Corporate systems: analytics/BI, loyalty, ERP, e-commerce,
              multi-store reporting, price-book management
```

**Why this shape, concretely:**

- **Store resilience is the core payoff.** Register → Edge Server →
  KDS/pickup keeps working over the store's own LAN/Wi-Fi even when the
  WAN link to the cloud is down. Only the store↔cloud leg is affected by an
  internet outage; in-store fulfillment doesn't stop. This is Couchbase's
  own stated use case for the product: a retail chain running local POS
  off on-prem edge servers that "continue to service customers even in case
  of internet outages."
- **Access is enforced twice, cheaply - at two different grains.** The
  cloud side already filters what reaches a given store via channels on
  the App Endpoints (document-level); the store's own Edge Server then
  filters what a given *device* can read/write via its own local
  per-collection `access` grants (collection-level, not document-level -
  see §3c for the confirmed mechanism and why it's coarser than the cloud
  layer) - with zero network round-trip to the cloud for that second
  check.
- **Peripherals get a real integration point.** Anything that can't (or
  shouldn't) run a full Couchbase Lite SDK - a receipt printer bridge, a
  scale, a self-checkout kiosk - talks to Edge Server's plain REST API
  instead. One caveat worth flagging as a design/compliance boundary, not
  a technical one: raw payment-card data should never ride this
  general-purpose document-sync path un-tokenized - tokenize at the
  payment terminal/gateway *before* anything payment-related becomes a
  synced document, independent of which sync product is in play.
- **HA is opt-in per store, not all-or-nothing.** Edge-to-edge sync gives a
  primary-backup pair for stores where a single point of failure at the
  edge box itself is unacceptable (high-volume/flagship locations); smaller
  stores can run a single instance, since the blast radius of losing it is
  that one store, not the chain.

## 6. Operational realities at fleet scale

The tradeoffs that only show up once this is thousands of stores, not one:

- **Connection count collapses.** Today's "every device talks directly to
  the cloud" shape needs `stores × devices × scopes` long-lived WAN
  connections into Capella App Services. With one Edge Server per store,
  it's `stores × scopes`. For a 2,000-store chain with ~6 devices/store and
  4 scopes, that's **8,000 connections instead of 48,000** - meaningfully
  different load/cost profile on the App Services side, and far fewer
  independent things that can be individually mis-configured.
- **Credential sprawl drops the same way.** One App User per store
  (Edge Server's own credential) replaces one per device; device-level
  identity/access moves to Edge Server's local users/roles, managed
  per-store instead of per-device in the cloud.
- **New infrastructure to run, though.** This is genuinely new
  infrastructure - a process that needs to be provisioned, configured,
  monitored, patched, and upgraded **independently in every single store**,
  which is a materially different operational model than "everything lives
  in one managed cloud service":
  - **Provisioning**: a templated config (this store's database path, its
    own channel list, its own App User credential - generated/rotated
    centrally, not copy-pasted) rendered per store and deployed through
    whatever fleet/config-management tooling already manages in-store
    hardware.
  - **Monitoring**: Edge Server supports console + file logging with
    per-domain levels (REST/Listener/DB/Query/Sync) and audit logging with
    selectable event IDs - all of which needs to ship to a **central**
    observability stack, since an Edge Server that silently dies in one
    store is otherwise invisible from HQ.
  - **Version/config rollout**: thousands of independent daemons instead of
    one centrally-managed service means staged/canary rollout by store
    wave, not a single deploy.
  - **Hardware lifecycle**: the box itself (however small) has a
    procurement, failure, and replacement cycle a pure-cloud design never
    has to think about.
- **Net tradeoff**: meaningfully better offline resilience and lower
  steady-state connection/credential overhead at the cloud tier, paid for
  with real per-site operational surface area that a "every device talks
  straight to the cloud" design never has to carry. That operational cost
  is the actual thing to size against the outage/resilience requirement
  before committing to this shape chain-wide.

## Sources

- [Introducing Couchbase Edge Server](https://docs.couchbase.com/couchbase-edge-server/current/introduction/intro.html)
- [Edge Server Configuration Schema](https://docs.couchbase.com/couchbase-edge-server/current/configuration/edge-server-configuration.html) / [raw schema](https://packages.couchbase.com/couchbase-edge-server/config_schema.json)
- [Remote Sync with App Services / Sync Gateway](https://docs.couchbase.com/couchbase-edge-server/current/sync/remote-sync.html)
- [Sync with Edge Server (edge-to-edge)](https://docs.couchbase.com/couchbase-edge-server/current/sync/edge-to-edge-sync.html)
- [Edge Sync with Couchbase Lite](https://docs.couchbase.com/couchbase-edge-server/current/sync/edge-sync-cbl.html)
- [Document Access with Edge Server (REST)](https://docs.couchbase.com/couchbase-edge-server/current/rest-based-access/document-access.html)
- [Manage Replication with Edge Server (REST)](https://docs.couchbase.com/couchbase-edge-server/current/rest-based-access/replication.html)
- [Edge Server Public REST API reference](https://docs.couchbase.com/couchbase-edge-server/current/public-api-reference/index.html)
- [Couchbase Edge Server release notes](https://docs.couchbase.com/couchbase-edge-server/current/product-notes/release-notes.html)
- [Couchbase Edge Server supported platforms](https://docs.couchbase.com/couchbase-edge-server/current/product-notes/supported-platforms.html)
- [Sync Gateway - Roles/channels model Edge Server's role system mirrors](https://docs.couchbase.com/sync-gateway/current/roles.html)
- [Couchbase Lite for JavaScript known limitations](https://docs.couchbase.com/couchbase-lite-javascript/current/known-limitations.html) (source of the CBL-JS/Edge Server incompatibility callout)
- [Meet Couchbase Edge Server (blog)](https://www.couchbase.com/blog/couchbase-edge-server-lightweight-sync/)
