# Epic: Edge Server + unified React POS

**Goal:** move the *entire* brewpos demo - Register, KDS (espresso/warming),
Pickup, Manager, and the label station - behind Couchbase Edge Server,
rebuilt as one React app, replacing both prior client populations: the
browser pages that talked straight to Capella App Services via Couchbase
Lite for JavaScript, and the native Flutter/Kotlin label station that was
the only thing actually using Edge Server. See
[`docs/edge-server-design.md`](../../edge-server-design.md) §5 for the
reference architecture this now matches - every in-store screen sitting
behind one Edge Server per store.

> **Revision note (2026-08-26): major direction change from the epic's
> original scope.** Everything below this note describes the epic as
> originally scoped and built (stories 1-6, Done) - a single native label
> station added *alongside* the unchanged browser app, Edge Server touching
> only that one device. That shipped and worked. The epic has since been
> redirected, at the customer's request, to something larger: they're
> building their own POS client in React and want it - not a native app -
> to be the thing behind Edge Server, for every role. Concretely:
>
> - **The Android/Flutter label station is dropped** (`apps/label_station`,
>   `apps/label_station_native` removed from the working tree - story 6's
>   hard-won sync fixes are preserved in git history and in this epic's own
>   revision notes, not lost).
> - **The old browser app (`app/main.py` + Jinja templates + vanilla JS,
>   talking directly to Capella) is replaced**, not kept running alongside
>   the new one - by one React SPA (`webapp/`) with a role picked at setup
>   (Register / KDS Espresso / KDS Warming / Pickup / Manager / Label
>   Station), all talking to Edge Server.
> - **The data model collapsed from 4 scopes to 1** (`pos`, all 8
>   collections - see `docs/data-model.md`'s own revision note) specifically
>   so Edge Server needs one App Endpoint / one `replications` entry instead
>   of four - a direct response to the config.json complexity the 4-scope
>   layout produced once Edge Server had to carry the *whole* app instead of
>   one device's slice of it.
> - **A new hard blocker, found and resolved before any of this was built**:
>   Couchbase Lite for JavaScript cannot connect to Edge Server at all (a
>   documented SDK limitation - see `docs/edge-server-design.md` §3's
>   callout), so the React app talks to Edge Server's plain REST API
>   (keyspace CRUD, ad-hoc SQL++ `_query`, SSE changes-feed) instead of a
>   local CBL database + replicator. And Edge Server itself sends no CORS
>   headers and has no CORS config key at all (confirmed live against the
>   running container) - resolved with a CORS-only Caddy reverse-proxy
>   sidecar in `edge-server/docker-compose.yml`, zero app logic, so the
>   browser still talks straight to the edge tier rather than through a
>   bespoke backend.
>
> Stories 1-4 stay **Done** with revision notes (the underlying
> provisioning/RBAC mechanisms didn't change, only the scope/collection
> layout and the set of local roles). **Stories 5-6 (Flutter bootstrap/
> sync) and 11 (backlog KDS mode) are removed entirely**, not just marked
> superseded - they described work that will never be built as its own
> deliverable (Flutter is dropped; the KDS-role idea is just what
> `/kds/espresso` and `/kds/warming` already are in the unified app). Their
> genuinely reusable findings (the sync-direction bug, the RBAC-grain
> finding) are preserved as citations in the stories that replaced them and
> in `edge-server/README.md`, not lost. The remaining stories were
> **renumbered to close the gap** - old 7/8/9/10 are now 5/6/7/8 - so the
> sequence below reads as the actual, current build order with no dead
> entries in it.

## What's being added, concretely

**One React app, six roles, all behind Edge Server.** At setup, a device
picks a role (Register / KDS Espresso / KDS Warming / Pickup / Manager /
Label Station) and stores an Edge Server host/port + device credential
(`webapp/`'s onboarding screen, story 7). Every role talks to the same
Edge Server instance via plain REST + SSE - no Couchbase Lite anywhere in
the browser. The label station's job (the moment a line item lands at its
station, show a printable label before prep starts) is now just one more
role/route in the same app, not a separate device population on a separate
stack.

## Decisions already made (don't relitigate mid-implementation)

| Decision | Choice | Why |
|---|---|---|
| Client stack | ~~Flutter, then native Android (Kotlin)~~ **→ React (Vite, plain JS), one SPA, six role-based views.** | Customer is building their own POS client in React and wants Edge Server behind all of it, not just a label device. |
| How the browser reaches Edge Server | **Plain REST + SSE changes-feed**, no Couchbase Lite SDK. | Couchbase Lite for JavaScript cannot connect to Edge Server at all (documented SDK limitation) - this is design doc §3b's "any plain HTTP client" path, already part of Edge Server's design. |
| CORS + connection limits | **A Caddy reverse-proxy sidecar** in front of Edge Server (`edge-server/docker-compose.yml`), not a bespoke backend - CORS headers, and HTTPS (`tls internal { on_demand }`) to unlock HTTP/2. | Edge Server sends no `Access-Control-Allow-Origin` and has no CORS config key at all (confirmed live) - a browser `fetch()` straight to 59840 is blocked outright. Separately, HTTP/1.1's 6-connections-per-origin cap was hit for real once multiple roles were open as tabs (each live view holds an SSE connection open) - reproduced live as writes hanging, not just missed updates. HTTP/2 removes the cap but only negotiates over TLS, hence the proxy also terminates TLS now. The proxy itself still adds zero app logic, just headers/protocol - the browser still authenticates to Edge Server as itself. See `edge-server/README.md`'s CORS section. |
| Data model scopes | ~~4 scopes (catalog/people/operations/inventory)~~ **→ 1 scope (`pos`), all 8 collections.** | Edge Server now sits behind the *whole* app, not one device's 2-collection slice - 4 scopes would have meant 4 App Endpoints, 4 credentials, and a 4x-repeated `edge-server/etc/config.json`. Collapsed specifically to make that file (and the App Services setup) tractable. Access control is unaffected - it was always collection-level, never scope-level. |
| Local device RBAC | **One local user per role** (`register-1`, `kds-1`, `pickup-1`, `manager-1`, `label-1`), collection-level `read`/`write` per story 4's confirmed mechanism. | `kds-1` is shared by both stations (station filtering is client-side regardless, per story 4's finding - Edge Server has no per-station primitive locally). |
| Where Edge Server runs | **Unchanged**: your Mac/Linux dev box, via Docker. | Same as the original epic - see story 1. |
| Label printing | **Unchanged**: render/preview only ("Simulate Print"), no real thermal-printer integration. | Still out of scope - hardware-dependent, distinct future effort. |
| Old browser app + native label station | **Both removed**, not kept running alongside the new app. | The React app is a full replacement, not an addition - keeping three client populations alive at once (old browser, native label, new React) would triple the maintenance surface for no demo value. |

## Core requirement - the one thing every story is in service of

**An order placed on the React Register must show up live on every other
role that needs to see it - KDS, Pickup, Manager, Label Station - all
through Edge Server, with no direct Capella connection from any browser
tab.** This is a stronger version of the original epic's core requirement
(which only asked this of the label station): now *every* screen's live
update depends on Edge Server's changes-feed working correctly, not just
one device's. `generate_orders.py`/`simulate_traffic.py` still exist to
keep screens busy *during* a demo (story 8) - still not the proof sync
works; a real order clicked through the React Register is.

**Revised 2026-08-26**: "shows up live" isn't simultaneous across every
role anymore, by design - KDS specifically waits for its item's Label
Station print-acknowledgment before it appears (story 5/6's revision),
rather than reacting to the raw order write directly. The requirement
still holds, just routed through one more real write in between.

## Target architecture for this release

```
                 Browser (React SPA, webapp/, one build, role picked at setup)
        Register | KDS Espresso | KDS Warming | Pickup | Manager | Label Station
                                    │
                                    │  fetch() - Basic auth per device role,
                                    │  REST CRUD + SQL++ _query + SSE changes-feed
                                    ▼
                    Caddy CORS proxy (edge-server/docker-compose.yml)
                                    │
                                    ▼
                         Edge Server (Docker, unchanged from story 1)
                    local db `store`, single scope `pos`, all 8 collections
                    local users.json: register-1 / kds-1 / pickup-1 /
                    manager-1 / label-1 (collection-level read/write, §3c)
                                    │  1 `replications` entry (was 4)
                                    ▼
                Capella App Services - single `pos` App Endpoint (was 4)
                                    │
                                    ▼
                          Capella Server bucket `brew`
```

Every role's writes and reads go through the same Edge Server instance -
the fan-out that used to happen via Capella's channels, watched directly by
each browser tab, now happens once at Edge Server (pulled from Capella) and
is queried/filtered client-side per role from there, the same
collection-level-RBAC-plus-client-side-station-filter pattern story 4 and
5 already established for the label station, now used by every role.

## Story sequence - actual execution order, no dead entries

```
1 → 2 → 3 → 4 → 5 → 6 → 7 → 8   - all Done (2026-08-26)
(Edge Server provisioned,        (webapp/: REST/SSE client, full feature
 connected to Capella, RBAC'd     parity across every role, printed-ack
 for all 5 local roles)           write-back, onboarding, demo script -
                                   all verified live, not just written)
```

Old stories 5, 6 (Flutter bootstrap/downstream-sync) and 11 (backlog KDS
mode) are **removed**, not renumbered past - see the revision note above
for why. Everything remaining was renumbered to close the gap; there is no
story 9+ or gap in the sequence anymore.

**Status column is a mirror, not the source of truth** - each story file's
own `**Status:**` line (top of the file) is authoritative.

| # | Story | Status | Delivers |
|---|---|---|---|
| ~~1~~ | ~~[Stand up Edge Server locally](01-stand-up-edge-server-locally.md)~~ | ~~Done (revised)~~ | ~~Edge Server (Docker) running, now fronted by a CORS-only Caddy proxy~~ |
| ~~2~~ | ~~[Provision the local database](02-provision-edge-server-local-database.md)~~ | ~~Done (revised)~~ | ~~Local schema expanded from operations-only to all 8 collections under the single `pos` scope~~ |
| ~~3~~ | ~~[Connect Edge Server to Capella upstream](03-connect-edge-server-to-capella-upstream.md)~~ | ~~Done (revised)~~ | ~~One `replications` entry (was 4) against the single `pos` App Endpoint~~ |
| ~~4~~ | ~~[Define local device RBAC](04-define-local-device-rbac.md)~~ | ~~Done (revised)~~ | ~~5 local roles (register-1/kds-1/pickup-1/manager-1/label-1), collection-level read/write~~ |
| ~~5~~ | ~~[React app + Edge Server REST/SSE client](05-react-app-and-edge-server-client.md)~~ | ~~Done~~ | ~~`webapp/` scaffold, the `edge/` REST+SSE client layer, and full feature parity across every role (Register/KDS/Pickup/Manager/Label Station) - verified live in a real browser~~ |
| ~~6~~ | ~~[Printed-acknowledgment write-back](06-printed-acknowledgment-writeback.md)~~ | ~~Done~~ | ~~"Acknowledge Printed" writes an audit event, Label Station → Edge Server → Capella~~ |
| ~~7~~ | ~~[Device onboarding + role picker](07-device-onboarding-and-credentials.md)~~ | ~~Done~~ | ~~First-run setup screen: Edge Server host/credential + role (all 6), `localStorage`-backed~~ |
| ~~8~~ | ~~[End-to-end demo script + offline resilience](08-end-to-end-demo-script-and-offline-resilience.md)~~ | ~~Done~~ | ~~Repeatable demo script for the *whole store* now behind Edge Server, plus the WAN-down resilience moment - both verified live~~ |

## Cross-cutting open questions (resolved before this direction's implementation started)

**Resolved 2026-08-26, before any React code was written:**

- **Can a browser reach Edge Server at all?** No, not via Couchbase Lite -
  confirmed via `docs/edge-server-design.md`'s existing §3 callout (not
  newly discovered, but newly load-bearing once the target client became a
  browser app instead of a native one). REST + SSE is the confirmed path
  instead (§3b).
- **Does Edge Server support CORS?** No - live-tested directly against the
  running `brewpos-edge-server` container: no `Access-Control-Allow-Origin`
  header on any response, authenticated or not, preflight or not, and no
  CORS key anywhere in the config schema or this repo's own hands-on
  investigation notes. Resolved with a CORS-only Caddy sidecar.
- **Does collapsing scopes change anything about RBAC?** No - confirmed by
  re-reading story 4's own finding: Edge Server's local access control was
  always collection-level (`store.<scope>.<collection>` keyspace), never
  scope-level, and App Services' sync functions were always
  collection-level too (one function per collection, not per scope). Fewer
  scopes means fewer App Endpoints/`replications` entries, not a different
  access-control shape.

**Everything below this line is preserved from the epic's original,
Flutter/native scope as historical context**, even though the stories that
originally carried some of it (5, 6) are now removed - the findings
themselves (Edge Server's real users.json schema, the collection-level RBAC
finding, the deprecated-`ReplicatorConfiguration` bug, `enable_client_sync`'s
inverted direction) are still accurate and still cited by the current
stories where relevant; they just no longer describe the active
implementation path. The full native-client writeup these bug findings
came from lives on in `edge-server/README.md`'s "Story 6 (superseded)"
section, not in a story file anymore.

- ~~Edge Server's public API interface/database naming, exact port and path
  conventions~~ - **confirmed**: one REST interface (`interface` config
  key, default `0.0.0.0:59840`), no separate admin port.
- ~~Where local users/roles are authored~~ - **confirmed**: a `users` JSON
  file (path referenced from config), hand-edited for custom access
  grants, `--add-user` CLI only for two built-in roles (`admin`/
  `replicate`).
- **`users.json`'s real top-level format is flat**
  (`{"<username>": {"password": "<bcrypt-hash>", "roles": [...]}}`), not
  a `{"roles": {...}, "users": {...}}` split.
- **Local device RBAC is collection-level `read`/`write`, not
  channel-level.** The real mechanism: `"enable_user_access_control": true`
  at `config.json`'s top level, plus a per-user `"access": {"<database>.
  <scope>.<collection>": ["read"|"write"]}` map in `users.json` - grain is
  **collection**, not document/channel. Station-level filtering happens
  client-side in the querying app - now true for every role, not just the
  label station.
- **Index creation over REST is confirmed unsupported** - the ad-hoc query
  endpoint has no `CREATE`/DDL statement type in its grammar at all. Local
  SQL++ queries against a specific collection address it via the URL path,
  and use a literal `FROM _` inside the query body.
- **`enable_client_writes: true` is required for any local REST write to
  succeed, full stop** - defaults to `false`.
- **The deprecated `ReplicatorConfiguration(Database, Endpoint)` constructor
  and `enable_client_sync`'s inverted push/pull direction** were the real
  root causes behind what originally looked like an Edge Server named-scope
  bug (full writeup in `edge-server/README.md`'s "Story 6 (superseded)"
  section) - moot now that the client is REST-based, not a native
  `Replicator`, but kept as a reminder that Edge Server's own behavior was
  correct throughout; the bugs were client-side.
