# Story 4: Define local device RBAC

**Status:** Done (2026-08-25)
**Depends on:** [3 - Connect Edge Server to Capella upstream](03-connect-edge-server-to-capella-upstream.md)

**Result**: `label-1` local user created with `read` access on
`operations.orders`/`operations.order_status_events`, confirmed via a full
positive/negative test matrix. **One significant, corrected finding along
the way**: Edge Server's local access control is **per-collection
`read`/`write` permissions, not per-channel document filtering** - the
design doc's original §3c model (mirrored from Sync Gateway,
`collection_access`/`admin_channels` narrowing visibility to a *subset* of
documents) doesn't exist here at all. `label-1` granted `read` on
`operations.orders` sees every order in that collection, espresso- and
warming-station line items alike - confirmed directly, not assumed. See
[edge-server/README.md](../../../edge-server/README.md)'s "Story 4"
section for the full investigation (binary strings extraction included -
nothing in the public docs described this schema accurately).

> **Revision note (2026-08-26)**: expanded from one local role (`label-1`)
> to **five** - `register-1`, `kds-1`, `pickup-1`, `manager-1`, `label-1` -
> now that Edge Server sits behind every POS role, not just the label
> station. The mechanism below (collection-level `read`/`write`, no
> channel concept locally) is completely unchanged - confirmed still
> accurate provisioning the 4 new roles, nothing new to discover there.
> Keyspace prefixes also changed from `store.<catalog|people|operations|
> inventory>.<collection>` to `store.pos.<collection>` (single scope - see
> story 2's revision note). Current `edge-server/etc/users.json` roles:
>
> | User | Read | Read+Write |
> |---|---|---|
> | `register-1` | `stores`, `menu_items`, `modifiers`, `employees`, `customers` | `orders`, `order_status_events`, `stock_levels` |
> | `kds-1` | `employees` | `orders`, `order_status_events` |
> | `pickup-1` | - | `orders`, `order_status_events` |
> | `manager-1` | `employees`, `orders`, `order_status_events`, `stock_levels` | - |
> | `label-1` | `orders` | `order_status_events` |
>
> `kds-1` is shared by both stations (station filtering is client-side
> regardless - see the finding below, unchanged). `manager-1` is read-only
> everywhere, matching the old Manager dashboard's behavior exactly. All 5
> passwords generated the same way as `label-1` originally was:
> `--add-user` for the bcrypt hash, then hand-edit the `access` block.

## Why

This is the story that makes the RBAC discussion behind this whole epic
real: a device-specific local credential, enforced by Edge Server itself,
layered under the store-level credential from story 3. Now exercised by
every role in the app, not just one device.

## The real mechanism (confirmed by extracting strings from the binary + trial-and-error, not from docs)

Public docs describe this file's schema inaccurately (search results kept
surfacing Sync Gateway's `collection_access`/`admin_channels`/
`admin_roles` shape, which Edge Server flatly rejects). What's actually
true, confirmed against a running instance:

- `edge-server/etc/config.json` needs a **top-level** (not nested under
  `databases.store`) `"enable_user_access_control": true` - without it,
  any user with an `access` block fails to start with an explicit error
  naming the missing setting.
- `edge-server/etc/users.json` stays flat (per story 1), and a user's
  `access` property is a map from **full keyspace**
  (`"<database>.<scope>.<collection>"`, e.g. `"store.operations.orders"`)
  to an array of permission strings. **Only `"read"` and `"write"` are
  valid** - `pull`, `push`, `admin`, `create`, `update`, `delete`, `GET`
  all fail startup with `Invalid permission 'X' for user 'Y'`.
- There is **no channel concept anywhere in this file**. Nothing named
  `channels`, `admin_channels`, or `collection_access` is even present in
  the binary (confirmed via `strings`) - not a doc gap, a genuinely
  different, coarser access-control model than Sync Gateway's.
- The `--add-user` CLI still only handles the two **built-in** roles
  (`admin`/`replicate`) - custom `access` grants are hand-edited in either
  case, same as before.

## Scope / Acceptance criteria

- [x] `edge-server/etc/config.json` gained
      `"enable_user_access_control": true` at the top level.
- [x] `edge-server/etc/users.json` gained `label-1`, created via
      `--add-user` (no `--role`, so no built-in role) for a proper bcrypt
      hash, then hand-edited to add the confirmed `access` shape:
      ```json
      "label-1": {
        "password": "<bcrypt-hash>",
        "access": {
          "store.operations.orders": ["read"],
          "store.operations.order_status_events": ["read"]
        }
      }
      ```
      **Both** operations collections, not scoped to a single station's
      channel - because there's no channel mechanism to scope by locally
      (see above). This is the actual scope this story can deliver, not
      the narrower one originally planned.
- [x] `label-1`'s password (`LabelStation2026!`, local-dev-only) is
      distinct from story 3's `store-10492-edge` and story 1's `admin`
      bootstrap credential - three independent, independently-rotatable
      layers, confirmed still true even though layer 2's grain changed.
- [x] Restarted after every `users.json`/`config.json` edit - **hot-reload
      was never tested, restart is what was verified working** (unchanged
      from story 1's posture).
- [x] **Positive test**: `label-1` reads both granted collections - `200`
      on `GET /store.operations.orders/` and
      `GET /store.operations.order_status_events/`.
- [x] **Negative test 1**: `label-1` attempts a write (`PUT`) to
      `operations.orders`, which only has `read` granted - `403`,
      confirmed.
- [x] **Negative test 2, revised from the original plan**: the original
      AC asked for "reading a channel it doesn't hold" - not applicable,
      since channels aren't a local concept. Ran the test that actually
      matters instead: queried `operations.orders` as `label-1` and
      confirmed the result set includes **both** `ESPRESSO_BAR` and
      `WARMING_STATION` line items - proof (not assumption) that no
      station-level filtering happens server-side. This is the finding
      that reshapes the rest of the epic - see below.
- [x] The built-in `admin` role (story 1) re-checked after enabling
      `enable_user_access_control` - still unrestricted (`200` on
      everything), confirming the feature adds a new restriction path
      without retroactively narrowing the built-in role.

## Out of scope

- mTLS / client-cert identity mapping - Basic auth is enough for this demo.
- Any local user beyond the 5 roles above - none currently planned.
- Changing `sync-functions.js` or any Capella-side config - this story is
  entirely local to Edge Server.

## What this means for the rest of the epic (read this before building story 5)

**Station-level filtering (`store-10492-espresso` only, not warming) has
to happen client-side, in the React app's own query** - the same
`WHERE i.station = $station`-shaped filter story 5 already planned to use
for other reasons (matching `app/static/js/kds.js`'s query shape). That
filter is now **also load-bearing for access control**, not just query
convenience: Edge Server itself will hand `label-1` every order regardless
of station, and the app must not display/act on items outside its own
station even though it technically *received* them. Story 5/6 should call
this out explicitly rather than silently relying on a query filter that
happens to also look like an access boundary.

Design doc §3c's two-layer model still holds, just corrected at layer 2:

| | §2 (story 3) | §3c (this story) |
|---|---|---|
| Controls | Which documents enter Edge Server's local db from the cloud at all | Which **collections**, and **read vs. write**, a local credential can touch |
| Grain | Document-level (channels) | **Collection-level** (not document-level - corrected from the original channel-based assumption) |
| Enforced by | Capella's sync functions | Edge Server's `access` permission map |

## Technical notes

- **Authoring workflow for this repo**: hand-edit `edge-server/etc/users.json`
  directly - unchanged conclusion from the original plan, just with the
  correct schema now. A small provisioning script (mirroring
  `scripts/assign_app_service_channels.py`'s shape) is still the natural
  next step if this needs to become repeatable/scripted, not built here.
- If per-station enforcement is ever required at the Edge Server layer
  itself (not just client-side), the next thing to investigate is whether
  a **separate local database per station** (each with its own
  `access`-restricted collection set) is more honest than relying on
  client-side filtering - not pursued in this story since it would mean
  restructuring story 2's schema, and client-side filtering is an
  accepted, explicit tradeoff for this demo's scope.

## Open questions / risks

- ~~Whether `admin_channels` alone gates writes, or only reads~~ - **moot
  post-correction**: there's no `admin_channels` concept; `read`/`write`
  are independent permissions directly, confirmed via the negative test.
- ~~Whether reads are silently filtered to granted channels, or a request
  outside them is rejected outright~~ - **answered, but not the way
  expected**: there's no channel-based filtering to be silent or explicit
  about. A collection with no `access` entry at all returns `403`
  (confirmed in story 4's testing against `order_status_events` before it
  was granted); a granted collection returns everything in it.
- Hot-reload vs. restart-required for `users.json`/`config.json` changes -
  still genuinely untested either way, same open item as story 1.
