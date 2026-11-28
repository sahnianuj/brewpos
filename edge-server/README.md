# Edge Server (local dev instance)

Implements [story 1](../docs/stories/edge-demo-release/01-stand-up-edge-server-locally.md)
of the [edge demo release](../docs/stories/edge-demo-release/README.md).
Runs via Docker - confirmed working on this machine 2026-08-24/25 against
`couchbase/edge-server:latest`, which resolved to server version
**CouchbaseEdgeServer/1.1.0** (confirmed via a live response's `Server`
header - matches the version `docs/edge-server-design.md` was researched
against).

> **Revision note (2026-08-26): epic direction changed - read this before
> the rest of the file.** Edge Server now sits behind a full React POS app
> (`webapp/`, all roles: Register/KDS/Pickup/Manager/Label Station), not
> one native Flutter/Kotlin label device. Two consequences, both covered in
> their own sections below:
> 1. **The data model collapsed from 4 scopes to 1** (`pos`, all 8
>    collections) - `config.json`'s `collections`/`replications` went from
>    2-collections-in-`operations` to all 8 in `pos`, and from (briefly) 4
>    `replications` entries back down to 1, targeting the single `pos` App
>    Endpoint. See "Story 2" and "Story 3" below, both revised in place.
> 2. **A new finding, not part of the original epic**: Edge Server has no
>    CORS support at all - see the new "CORS: Edge Server has none" section
>    below, and `Caddyfile` for the fix.
>
> `users.json` also grew from one role (`label-1`) to five - see "Story 4"
> below, revised in place.

## Quick start (from the repo root)

```bash
make edge-config   # generate etc/config.json + etc/users.json from ../.env
make edge-pull     # pull the couchbase/edge-server + caddy images
make dev           # start Edge Server + proxy, check sync health, run the web app
```

`make edge-config` creates both gitignored files: `config.json` from
`config.example.json` with the Capella target and the `store-10492-edge`
credential, and `users.json` with the local `admin` user
(`EDGE_SERVER_ADMIN_PASSWORD` in `.env`) plus the five device roles,
using the image's own `couchbase-edge-server --add-user`. Other targets:
`make edge-up` / `edge-down` / `edge-logs`, and `make offline` /
`make online` for the offline-resilience demo. The rest of this file is
the build log of how this setup was worked out.

## Layout

```
edge-server/
├── docker-compose.yml
├── Caddyfile                 # committed - CORS-only reverse proxy config, see below
├── etc/
│   ├── config.json           # gitignored - real config (has the upstream credential)
│   ├── config.example.json   # committed - reference copy, single-scope shape
│   └── users.json            # gitignored - bcrypt password hashes, 5 local roles
└── databases/                # gitignored - runtime .cblite2 state
    └── store.cblite2/
```

## CORS: Edge Server has none

**Confirmed by live-testing directly against the running container** (not
a doc gap - checked the actual response headers): Edge Server sends no
`Access-Control-Allow-Origin` header on any response, authenticated or
unauthenticated, preflight `OPTIONS` or not, and there is no CORS-related
key anywhere in the config schema. A browser `fetch()` from `webapp/`'s
origin straight to port `59840` is blocked by the browser itself, auth
notwithstanding:

```bash
curl -i http://localhost:59840/store.pos.orders/ -H "Origin: http://localhost:5173"
# no Access-Control-Allow-Origin in the response, confirmed
```

**Fix**: `cors-proxy`, a `caddy:2` sidecar added to `docker-compose.yml`,
reverse-proxying to `edge-server:59840` (see `Caddyfile`). It adds
`Access-Control-Allow-Origin: *` (safe here - the only credential in play
is a Basic-auth `Authorization` header, never a cookie, so this never
needs `Access-Control-Allow-Credentials` or an origin-specific allow-list)
and answers `OPTIONS` preflight with `204` before forwarding anything else
- including the client's own `Authorization` header - straight through,
untouched. `webapp/` points at `https://<host>:8443`, never at `:59840`
directly. Verify:

```bash
curl -ki -X OPTIONS https://localhost:8443/store.pos.orders/ \
  -H "Origin: http://localhost:5173" -H "Access-Control-Request-Method: GET"
# expect 204 + Access-Control-Allow-Origin: *
```

### Why HTTPS/8443, not plain HTTP/8080 - a second bug found later, testing `webapp/` for real

The proxy originally ran plain HTTP on `8080` - CORS was the only known
gap at that point. **Found the hard way testing the actual app with
multiple roles open as tabs** (story 5, 2026-08-26): every live view holds
an SSE connection open via `useLiveQuery` for as long as it's mounted, and
browsers cap concurrent connections to **6 total per origin on HTTP/1.1**.
With this demo's realistic usage - several roles open as tabs in one
browser, Label Station alone using 2 SSE connections - that ceiling was
hit for real and reproduced directly: with 6 tabs open, submitting an
order from the Register tab **hung indefinitely**, queued behind the other
tabs' held-open streams; no error, just silence, which read exactly like
"the browser app isn't showing changes until refresh" - and worse, it
could also silently stall writes, not just reads.

**Fix**: HTTP/2, which multiplexes unlimited streams over one TCP
connection, removing the ceiling entirely. Browsers only negotiate HTTP/2
over TLS, never plain HTTP - which is the actual (and only) reason this
proxy needs a certificate at all, not confidentiality (this is still
localhost/LAN-only traffic). `Caddyfile` now serves `:8443` with `tls
internal { on_demand }`.

**One gotcha along the way**: a bare `tls internal` (no `on_demand`)
doesn't work for a site address like `:8443` with no hostname in it -
Caddy has nothing to pre-provision a cert for, and every TLS handshake
failed outright with a generic "internal error" alert, before a
certificate was ever presented (confirmed via `openssl s_client` - "New,
(NONE), Cipher is (NONE)", no ALPN negotiated at all). `on_demand` issues
a cert for whatever host/IP is actually requested at connection time,
which also matters here since a real device might reach this via
`localhost`, `127.0.0.1`, or a LAN IP - not just one fixed name. Confirmed
working via `openssl s_client -alpn h2`, which reports `ALPN protocol: h2`
once `on_demand` is in place.

**The browser needs to trust this cert once** - it won't automatically:
- Chrome: `chrome://flags/#allow-insecure-localhost` -> enable -> relaunch
  - trusts self-signed certs on localhost permanently, the least-friction
  option for repeated demo runs.
- Or click through the "not secure" warning each session (Advanced ->
  Proceed) - works, just re-prompts every time.

## Running it

`make edge-up` / `make edge-down` / `make edge-logs` from the repo root do
the same as:

```bash
cd edge-server
docker compose up -d
docker compose logs -f edge-server   # watch startup; Ctrl-C to stop watching (container keeps running)
```

Stop / restart:
```bash
docker compose down          # stop and remove the container (volumes persist)
docker compose restart edge-server   # restart in place, e.g. after editing config.json/users.json
```

## The one real gotcha hit here: `users.json`'s actual format

Both the design doc's original research and a first attempt at this file
assumed a Sync-Gateway-shaped `{"roles": {...}, "users": {...}}` wrapper.
**That's wrong.** Edge Server failed to start with:

```
ERROR: (Server) Failed to start server: Missing 'password' for user 'roles'
```

- it was parsing the top-level `"roles"` key itself as a *username*. The
confirmed, actually-working format is **flat**: every top-level key in the
file is a username, and `couchbase-edge-server --add-user` writes it like
this (bcrypt hash generated automatically, not something you write by
hand):

```json5
// Couchbase Edge Server users file

{
    "admin": {"password":"$2a$12$hcle0zxWNgGBGZQmInyXneeDjyOZ4yhLfi0rCS/nQJ1ERQBvMaHQ2","roles":["admin"]}
}
```

Note the field is **`roles`** (a plain array), not `admin_roles` as an
earlier pass of story 4 assumed (that assumption came from Sync Gateway
docs bleeding into a web search result - corrected now). Whether a custom
role with `collection_access`/`admin_channels` lives under some other
top-level key turned out to be the wrong question entirely - **see the
"Story 4" section below**: the real mechanism is a per-user `access` map
of `read`/`write` permissions per collection, not channels at all.

## Bootstrap `admin` user

**Now generated by `make edge-config`**, with the password from
`EDGE_SERVER_ADMIN_PASSWORD` in `.env` - it's what `make dev`'s readiness
check and `make offline` / `make online` use. The original manual steps,
for reference:

Created for verification only - **not** any device's real credential
(story 4 creates `label-1` separately, scoped to `read`-only access on
just the two `operations` collections - see the "Story 4" section below):

```bash
docker compose exec edge-server couchbase-edge-server --add-user --create \
  /opt/couchbase-edge-server/etc/users.json admin --role admin --password '<password>'
docker compose restart edge-server   # picks up the new user - unconfirmed whether hot-reload exists,
                                      # restarting is what was actually verified to work
```

`--role admin` is one of the CLI's two built-in roles (the other is
`replicate`) - full REST access, not scoped to any collection/channel.

## Verifying it's up

```bash
# No credentials - confirms enable_anonymous_users is off by default (expect 401)
curl -i http://localhost:59840/store/

# With the bootstrap admin credential (expect 200 + db info JSON)
curl -i -u admin:'<password>' http://localhost:59840/store/
```

Confirmed output from the authenticated call on this machine:
```json
{"db_name":"store","db_uuid":"faddfe41d6714af2a3c6fb20397e859a","collections":{"_default":{"doc_count":0,"update_seq":0}}}
```

Only the default collection exists at this point - story 2 adds
`operations.orders`/`operations.order_status_events`.

## Story 2: local collections + the index question

> **Revised 2026-08-26**: expanded from 2 collections in the `operations`
> scope to all 8 collections in the single `pos` scope, now that Edge
> Server sits behind the whole POS app - see the top-of-file revision
> note. Everything below about the `collections` mechanism and the index
> finding is otherwise unchanged.

`config.json`'s `store` database's `collections` object - confirmed
working exactly as guessed in the story doc, no fallback needed:

```json5
"collections": {
  "pos.stores": {}, "pos.menu_items": {}, "pos.modifiers": {},
  "pos.employees": {}, "pos.customers": {},
  "pos.orders": {}, "pos.order_status_events": {},
  "pos.stock_levels": {}
}
```

Verify both exist (dotted `database.scope.collection` keyspace in the URL
path, confirmed):

```bash
curl -u admin:'<password>' http://localhost:59840/store.operations.orders/
curl -u admin:'<password>' http://localhost:59840/store.operations.order_status_events/
# => {"db_name":"store","db_uuid":"...","scope_name":"operations","collection_name":"orders",...}
```

**Index creation over REST: confirmed not supported.** Set
`enable_adhoc_queries: true` and tried `CREATE INDEX ... ON _(...)` against
`POST /{keyspace}/_query` (body: `{"query": "<SQL++>"}, not `statement` -
that field name errors with `"query is missing"`). Every DDL attempt
failed identically:

```json
{"status":400,"error":"Invalid Request","reason":"Invalid SQL++ query: N1QL syntax error near character 14"}
```

Isolated definitively by posting a bare `"CREATE"` and separately a plain
`"SELECT 1"` (no `FROM`) - **both** produced the exact same
`"N1QL error: missing the FROM clause"`. That proves the parser has no
`CREATE`/DDL statement type in its grammar at all here - it's a SELECT-only
query engine, not a syntax slip on this story's part. Plain `SELECT`
queries work fine once addressed correctly - the collection is implicit
from the URL path, so the `FROM` clause uses a literal underscore, not the
dotted collection name:

```bash
curl -u admin:'<password>' -XPOST http://localhost:59840/store.operations.orders/_query \
  --json '{"query": "SELECT META().id FROM _ LIMIT 5"}'
# => []  (empty - no documents yet, story 3 populates this)
```

**Conclusion (at the time)**: this story shipped **without**
`idx_orders_store_status` - an explicitly accepted demo-scale tradeoff
(same posture `scripts/setup_capella.py` already takes for its own
primary indexes), not a silently-skipped gap. Index creation over the
`_query` endpoint itself genuinely doesn't work (confirmed above) - that
part stands.

**Resolved differently, 2026-08-26**: indexes turned out to be reachable
after all, just not via REST DDL. Edge Server's config schema
(`config_schema.json`) has a per-collection `"indexes"` property -
`{"<name>": "<SQL++ field-list expression>"}` - declared statically in
`config.json`, applied when the database opens:

```json5
"pos.orders": {
  "indexes": { "idx_orders_store_status": "storeId, orderStatus, createdAt" }
}
```

Confirmed against the live instance: added indexes on all 6 collections
the app actually queries via ad-hoc SQL++ (matching each one's real
`WHERE`/`ORDER BY` fields), restarted with no errors, and every affected
query still returns `200`. **What's genuinely still unconfirmed**: the
`_query` endpoint has no `EXPLAIN` support (`400`, same error family as
the `CREATE INDEX` finding above), so there's no way to directly prove
the planner is *using* the index rather than Edge Server just silently
accepting a config key it ignores. "The config is valid and doesn't break
anything" is confirmed; "the planner uses it" is not - flagged honestly
rather than assumed either way. See story 2's own file for the same
writeup.

## Story 3: connecting to Capella upstream

> **Revised 2026-08-26**: the transcript below is kept exactly as recorded
> (against the original `operations` App Endpoint, 2 collections) - it's an
> accurate historical record of what was actually run and confirmed, and
> the mechanism/findings (the 3-layer IP-allowlist puzzle, the
> `enable_client_writes` requirement, the delete/`requireRole` finding) are
> all still accurate. What's since changed structurally: the target moved
> to the single `pos` App Endpoint (all 8 collections - see Story 2 above),
> `config.json` now has exactly 1 `replications` entry (not per-scope), and
> `store-10492-edge`'s channel grant expanded accordingly (see
> `scripts/create_edge_server_upstream_user.py`). Re-running any `curl`
> below against the current instance needs `store.pos.<collection>`, not
> `store.operations.<collection>`.

`config.json` gained a `replications` entry targeting
`wss://3xjwtsyzltrs8bt3.apps.cloud.couchbase.com:4984/operations`
(this repo's existing `operations` App Endpoint) using a new,
dedicated `store-10492-edge` App User -
`scripts/create_edge_server_upstream_user.py` creates it (channels
`store-10492`/`store-10492-espresso`/`store-10492-warming`, `operations`
endpoint only - not all 4).

### Getting the Admin API call to actually reach Capella

The public data port (4984) connected fine on the first try. The **Admin
API (4985)** - needed to create the App User - took three attempts to
unblock, each a genuinely different layer:

1. **Connection timed out** - the `operations` App Endpoint's own
   Settings > Allowed IP Addresses didn't include this machine's outbound
   IP. Fixed by allowing access from anywhere on that endpoint (a
   throwaway demo cluster - fine here, tighten for anything real).
2. **`403 Forbidden` from `awselb/2.0`** (not from Couchbase at all) on a
   generic `GET /operations/` - looked like another IP block, but the
   Capella cluster's own separate allowlist was already open. Turned out
   to be a **red herring**: the load balancer in front of the Admin API
   only routes a narrow allowlist of paths through at all (`_user`
   worked; a bare scope-root path and `_purge` both got the same
   infrastructure-level 403 regardless of auth or IP - see below).
3. **The actual `PUT /{scope}/_user/{username}` call worked immediately**
   once point 1 was fixed - `200 OK` from `Couchbase Sync
   Gateway/4.1.1 EE`.

Also worth knowing: this sandbox's default DNS resolver can't resolve
`*.apps.cloud.couchbase.com` at all (`nodename nor servname provided`),
even though the hostname resolves fine elsewhere (confirmed via `dig` and
independently via a fetch tool). `curl --resolve host:port:IP` was the
workaround used throughout this story's verification;
`scripts/create_edge_server_upstream_user.py` itself uses Python's
`urllib` and will hit the same resolution failure in an environment with
this same quirk - not a bug in the script, an environment-specific DNS gap
worth knowing about if it happens again.

### Pull confirmed, immediately and completely

```bash
curl -u admin:'<password>' http://localhost:59840/_replicate
# [{"task_id":1,...,"status":"Idle","progress":100,"docs_transferred":272}]
```
`operations.orders` doc_count went from 0 to **31**, `order_status_events`
to **211** - the exact seeded orders from `data/samples/orders.json`,
including `ORD-10492-8801` (Jordan Lee's Caffe Latte) used throughout this
epic's mockups.

### Push confirmed - but needed one more config key

A local write via REST initially failed with a plain `403 Forbidden` from
Edge Server itself - **`enable_client_writes` defaults to `false`** and
wasn't set. Added it to `config.json`, restarted, and the same write
succeeded (`201 Created`) and showed up on Capella (verified via the
public App Services API) within seconds, same revision ID both places.

### Bonus finding (not deliberately engineered): even Edge Server's own credential is bound by Capella's sync functions

Tried to delete the throwaway test document afterward and hit `403` two
different ways - directly via the public API as `app-user`, and via
Edge Server's own local delete (which then failed to *push* the deletion
upstream). Root cause: `sync-functions.js`'s `operations.order_status_events`
function requires `requireRole("manager")` for any delete, and
`store-10492-edge` only holds channel grants, no App Role. **Confirms
defense-in-depth is real, not just documented** - the store-level upstream
credential doesn't get a free pass around the same access-control rules
any other client is bound by. The Admin API's `_purge` endpoint would
normally bypass this, but hit the same path-allowlist 403 from the load
balancer as anything other than `_user`/`_role` on port 4985. **Net
result: one harmless orphaned test document
(`operations.order_status_events/evt_test_001`, `orderId: "ORD-TEST"`)
left on Capella** - doesn't match any real order, won't affect KDS/
Pickup/Manager queries, deletable later via Capella's own document browser
UI if it's ever worth the click.

### One thing this did *not* resolve

This story's push test does **not** confirm design doc §3c's second open
gap (how a *locally-created* document destined only for downstream
devices gets its channel, independent of Capella). The test document's
successful sync is fully explained by Capella's own sync function
(`channel("store-" + doc.storeId)`, based on `storeId`, ignoring whatever
`channels` field the client happened to send) - it says nothing new about
Edge Server's own local access control. That's still squarely story 4's
question to answer.

## Story 4: local device RBAC - and a real surprise about how it works

> **Revised 2026-08-26**: `users.json` grew from one role (`label-1`) to
> five (`register-1`, `kds-1`, `pickup-1`, `manager-1`, `label-1`), and the
> keyspace prefix moved from `store.operations.*` to `store.pos.*` (single
> scope). The mechanism/findings below - discovered against `label-1`
> specifically - are unchanged and apply identically to all 5 roles; see
> `docs/stories/edge-demo-release/04-define-local-device-rbac.md`'s own
> revision note for the current per-role access table.

**Headline finding: Edge Server's local access control is per-collection
CRUD permissions (`read`/`write`), not per-channel document filtering.**
The design doc's §3c model (mirrored from Sync Gateway - a role with
`admin_channels` narrowing visibility down to a subset of *documents*
within a collection) does not exist locally. A user granted `read` on
`operations.orders` sees **every** order in that collection - both
espresso- and warming-station line items - confirmed directly (see below),
not assumed. Station-level narrowing has to happen client-side in the
querying app, the same way the existing web KDS pages already filter with
`WHERE i.station = $station` - Edge Server just doesn't do it for you
locally.

### How the real schema was found

Nothing in the public docs describes this file's schema accurately (the
"Sync-Gateway-shaped `collection_access`/`admin_channels`" model earlier
drafts assumed doesn't exist here at all - confirmed by Edge Server
rejecting it outright). What actually worked was found by extracting
strings from the binary itself and trial-and-error against real startup/
runtime errors, in this order:

1. `strings` on the binary (copied out of the container, since the image
   doesn't include `strings`) turned up `channels`, `access`, `roles`,
   `disabled`, and the container labels `item of 'collections'` /
   `item of 'users'` - `collection_access`/`admin_channels`/`admin_roles`
   appear **nowhere** in the binary at all.
2. `"access": {"operations": {"orders": {"channels": [...]}}}` →
   `Unknown key 'collection_access' in item of 'users'` /
   `Unknown key 'admin_channels'...` / `Unknown key 'collections'...` for
   several guessed nestings - all rejected outright.
3. `"access": {"operations": {"orders": ["store-10492-espresso"]}}` (a
   bare channel-name array) → new, much more specific error: `User
   'label-1' has 'access' defined, but access control requires setting
   'enable_user_access_control: true' in the config`. First real
   confirmation `access` is the right key.
4. Added `"enable_user_access_control": true` **at the top level of
   `config.json`** (not nested under the database - nesting it there was
   silently ignored) → `(Server) Per-collection user access control is
   enabled.` on startup, but then `access permission array must be an
   array`.
5. Tried channel names, then CRUD-verb-looking strings, as array elements
   under various nestings - most produced `Invalid permission 'X' for user
   'label-1'` at startup (a clean, unambiguous rejection: `pull`, `admin`,
   `create`, `update`, `delete`, `GET` are all invalid). Only **`read`**
   and **`write`** passed validation.
6. Even with valid permissions, requests still 403'd until the **key
   itself** was corrected to the **full keyspace**
   (`database.scope.collection`, e.g. `"store.operations.orders"`) rather
   than just `scope.collection` (`"operations.orders"`, which parses
   without error but silently grants nothing).

### Confirmed working format

```json5
// edge-server/etc/config.json (top level, not nested under databases.store)
"enable_user_access_control": true
```

```json
// edge-server/etc/users.json
{
  "admin": {"password": "<bcrypt-hash>", "roles": ["admin"]},
  "label-1": {
    "password": "<bcrypt-hash>",
    "access": {
      "store.operations.orders": ["read"],
      "store.operations.order_status_events": ["read"]
    }
  }
}
```

`label-1`'s bcrypt hash was generated by `--add-user` first (no `--role`,
so no built-in role), then the `access` block was hand-added afterward -
the CLI has no flag for custom per-collection grants.

### Full verification matrix, all four outcomes confirmed

```bash
# 1. Positive - read granted -> 200
curl -u label-1:'LabelStation2026!' http://localhost:59840/store.operations.orders/
# 200

# 2. Positive - read granted on the other collection too -> 200
curl -u label-1:'LabelStation2026!' http://localhost:59840/store.operations.order_status_events/
# 200

# 3. Negative - only 'read' granted, no 'write' -> 403
curl -XPUT -u label-1:'LabelStation2026!' \
  http://localhost:59840/store.operations.orders/test_should_fail --json '{"foo":"bar"}'
# 403

# 4. The collection-grain-not-channel-grain finding, directly:
curl -u label-1:'LabelStation2026!' -XPOST http://localhost:59840/store.operations.orders/_query \
  --json '{"query": "SELECT o.orderId, i.station FROM _ AS o UNNEST o.items AS i"}'
# Returns BOTH "ESPRESSO_BAR" and "WARMING_STATION" rows - no channel
# filtering happened, confirming the headline finding above.
```

The built-in `admin` role (from story 1) was re-checked after enabling
`enable_user_access_control` and still gets an unrestricted `200` on
everything, as expected - the feature adds a new restriction path for
plain users, it doesn't retroactively restrict the built-in role.

## Story 6 (superseded 2026-08-26): native client dropped for React + REST

> The native Kotlin app this section describes (`apps/label_station_native`)
> is removed from the working tree - the epic moved to a React client over
> Edge Server's REST API (see the top-of-file revision note), not a native
> `Replicator`. **Kept below as historical record, not current
> instructions** - the two bug findings (deprecated `ReplicatorConfiguration`
> constructor, `enable_client_sync`'s inverted push/pull direction) are
> still conceptually useful: they're why `"push"` in `config.json` means
> "server pushes to clients," which matters for reasoning about the REST
> client's read/write roles too, even though the transport is different now.

### Downstream sync now confirmed fully working (historical - native client)

**Correction (2026-08-25, later the same day): the section below's
"Edge Server can't recognize named-scope collections" conclusion was
wrong.** Root cause was two bugs in the native app's own code:

1. `MainActivity.kt` used the deprecated `ReplicatorConfiguration(Database,
   Endpoint)` constructor alongside `.addCollection()`. That constructor
   implicitly binds the database's `_default` collection into the
   replication config on top of whatever `.addCollection()` adds
   (confirmed via `javap` on the actual class file extracted from the
   AAR) - Edge Server was correctly rejecting the resulting malformed
   config. Fix: the `ReplicatorConfiguration(Endpoint)` single-arg
   constructor, which has no implicit binding.
2. `enable_client_sync`'s `"push"`/`"pull"` value is from **Edge Server's
   own point of view**, not the client's - `"push"` means the server
   pushes to clients (client runs `PULL`); `"pull"` means the server
   pulls from clients (client must run `PUSH`). This story had it
   backwards, so a client requesting `PULL` against a `"pull"`-configured
   server correctly got `"Attempting to pull from a push-only
   replicator"`.

With both fixed - `"enable_client_sync": "push"`, the endpoint-only
constructor, `label-1`, `operations`-scope collections unchanged from
story 2/3 - downstream sync works with **no `_default`-scope workaround
and no conflict with story 3's upstream Capella sync**. Confirmed against
real order data replicated Capella → Edge Server → native app and
rendered correctly as label cards. Full writeup, including the original
(mistaken) investigation kept for its debugging technique, is in story
6's own file.

A third bug found along the way, unrelated to the above: `i.*` in a
`SELECT ... UNNEST o.items AS i` projection nests fields one level deeper
under key `i` rather than flattening them - select item fields explicitly
(`i.name AS name`, etc.) instead. Confirmed identical behavior via both
this REST `_query` endpoint and the on-device `Query` API.

**Broadened 2026-08-26, while building the React app (story 5)**: this
turns out not to be UNNEST-specific at all - `SELECT alias.* FROM _ AS
alias` nests the whole row under `alias` for **any** alias, UNNEST or not
(confirmed against `stores`/`orders`/`customers`, no UNNEST involved:
`SELECT s.* FROM _ AS s` returns `[{"s": {...}}]`). Even a bare `SELECT *
FROM _` (no alias at all) nests under key `"_"`. Every query in
`webapp/src/views/*.jsx` lists fields explicitly for this reason.

### Superseded investigation (kept for the debugging technique, not the conclusion)

After story 6's `cbl_flutter` path hit `"Invalid replicator configuration:
requiring at least one collection"` (see that story's file), built
`apps/label_station_native/` using the **official** Couchbase Lite Android
SDK to test whether the bug was `cbl_flutter`-specific. It reproduced the
identical error, which at the time seemed to rule out `cbl_flutter`:

1. Official SDK's current release (4.1.0, June 2026) got a *different*
   error first: `403 "Unsupported WebSocket protocol BLIP_3+CBMobile_4"` -
   a clean protocol-version mismatch (Edge Server 1.1.0 GA'd March 2025,
   predates this BLIP revision).
2. Pinned to `couchbase-lite-android-ktx:3.2.2` (2025-03-15, contemporary
   with Edge Server's GA) - protocol error gone, but Edge Server's own log
   showed **the identical** `"requiring at least one collection"` error,
   using `operations`-scope collections.
3. Swapped to `_default` scope (+ `admin` credential, to rule out RBAC) -
   **the error disappeared entirely**, replaced by a more specific
   `"Attempting to pull from a push-only replicator"`.

At the time this was read as "Edge Server 1.1.0 has a genuine
bug/limitation recognizing collections in a named (non-default) scope,
confirmed across 3 client SDKs." **That reading turned out to be wrong**
- see the correction above for what was actually going on.

Reworking `orders`/`order_status_events` themselves into `_default` scope
was also tried, and did appear to silently break story 3's upstream
Capella replication (`Idle`, zero documents, no error) - **that specific
observation (scope must match the remote for upstream sync) is still
believed accurate**, it just turned out to be moot once the real bugs
were fixed, since the `operations`-scope collections never needed to
move. Reverted to the original config either way, which is the state
that's now confirmed working.

### What this means for the epic's RBAC story

Design doc §3c's two-layer model still holds, with layer 2's grain
corrected (from the original story 4 finding, unaffected by this
correction):

- **Layer 1 (§2, story 3)**: Capella channel filtering - controls what
  documents enter Edge Server's local db from the cloud at all. Still
  exactly as designed, still real document-level filtering.
- **Layer 2 (§3c, this story)**: Edge Server's `access` permission map -
  controls which **collections**, and **read vs. write**, a local device
  credential can touch. Real, confirmed, working access control - just
  collection-grained, not document-grained.
- Anything finer than "this whole collection" (e.g. "only this station's
  items") is the **querying application's job** - exactly like the
  existing web KDS pages already do it. Story 7's label query already
  filters by `i.station = $station` client-side for unrelated reasons
  (the query shape); this finding confirms that filter is now also
  load-bearing for access control, not just convenience - worth a
  one-line callout when story 7 is built.

### How to verify downstream sync yourself

The working `config.json` database entry:
```json
"enable_client_sync": "push"
```
(`"push"` = the server pushes to clients; a read-only client runs
`ReplicatorType.PULL` against it - see the correction above for why this
is the opposite of what it looks like it should be.)

The relevant native app code (`apps/label_station_native/.../MainActivity.kt`):
```kotlin
val orders = database.createCollection("orders", "operations")
val events = database.createCollection("order_status_events", "operations")

val config = ReplicatorConfiguration(
    URLEndpoint(URI("ws://$EDGE_SERVER_HOST:$EDGE_SERVER_PORT/store"))
).apply {
    addCollection(orders, CollectionConfiguration())
    addCollection(events, CollectionConfiguration())
    setType(ReplicatorType.PULL)
    setContinuous(true)
    setAuthenticator(BasicAuthenticator(LABEL_USERNAME, LABEL_PASSWORD.toCharArray()))
}
```

Build, install, and watch it sync real data:
```bash
cd apps/label_station_native
./gradlew installDebug
adb shell am start -n com.couchbase.brewpos.labelstationnative/.MainActivity
```
The banner goes green ("✓ Synced live") and the screen fills with real
label cards pulled from whatever orders already exist in Capella/Edge
Server - no seeding step needed if stories 1-4 are already in their
known-good state.

Confirm on the Edge Server side there's no error for the connection:
```bash
docker compose -f edge-server/docker-compose.yml logs edge-server --since 1m
```
