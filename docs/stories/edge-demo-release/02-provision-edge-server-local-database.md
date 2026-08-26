# Story 2: Provision the local database

**Status:** Done (2026-08-25)
**Depends on:** [1 - Stand up Edge Server locally](01-stand-up-edge-server-locally.md)

**Result**: `edge-server/etc/config.json`'s `store` database now declares
both collections, confirmed live via REST. The dotted `scope.collection`
key form worked on the first try - no fallback needed. The index question
resolved the other way: **index creation over REST is confirmed
unsupported** on this Edge Server build (SELECT-only query grammar,
verified conclusively, not just unreachable by guesswork - see below). See
[edge-server/README.md](../../../edge-server/README.md)'s "Story 2" section
for the full transcript.

> **Revision note (2026-08-26)**: the local schema originally scoped here
> (2 collections, label-station-only) has been **expanded to all 8
> collections, under a single scope**, now that Edge Server sits behind
> the whole POS app (Register/KDS/Pickup/Manager/Label Station), not just
> the label device. It's also a **different scope name** - `pos`, not
> `operations` - because the source data model itself collapsed from 4
> scopes to 1 (see `docs/data-model.md`'s revision note): fewer scopes
> means fewer App Endpoints, so Edge Server needs one `replications` entry
> instead of four. `edge-server/etc/config.json`'s `collections` object now
> reads:
> ```json5
> "collections": {
>   "pos.stores": {}, "pos.menu_items": {}, "pos.modifiers": {},
>   "pos.employees": {}, "pos.customers": {},
>   "pos.orders": {}, "pos.order_status_events": {},
>   "pos.stock_levels": {}
> }
> ```
> Everything below about the dotted-keyspace mechanism, `enable_adhoc_queries`,
> and the index-over-REST finding is unaffected - none of that was
> scope-name-specific, only the *set* of collections declared changed. The
> "Out of scope: catalog/people/inventory" line below is superseded by this
> note - re-read it as historical context for why the original narrower
> scope was chosen, not as the current state.

## Why

Edge Server needs the full `pos` scope's collections locally that Capella
has - not just orders/events - now that every POS role (not only the label
station) queries through it. Story 3's replication has nowhere to land
documents, and the React app (story 5) has nothing to query, until this
exists.

## What this story actually changed

Story 1 left `edge-server/etc/config.json` with a `store` database and no
`collections` property (only the default collection existed). This story
added exactly one thing to that same file:

```json5
"store": {
  "path": "/opt/couchbase-edge-server/var/databases/store.cblite2",
  "create": true,
  "enable_adhoc_queries": true,
  "collections": {
    "operations.orders": {},
    "operations.order_status_events": {}
  }
}
```

`create: true` (already set in story 1) plus a named `collections` object
is what makes Edge Server create non-default collections on boot - no
separate REST call needed for that part, confirmed.

## Scope / Acceptance criteria

- [x] `edge-server/etc/config.json`'s `store` database gained the
      `collections` object above - **no `catalog`/`inventory`/`people`**,
      per the epic README's scope decision (line items already snapshot
      everything a label needs). **The dotted `scope.collection` key form
      is confirmed correct** - no error on restart, no fallback to a
      nested `{ "operations": { "orders": {}, ... } }` shape needed.
- [x] `docker compose restart edge-server`, then confirmed both
      collections exist via REST:
      ```bash
      curl -u admin:'<password>' http://localhost:59840/store.operations.orders/
      curl -u admin:'<password>' http://localhost:59840/store.operations.order_status_events/
      ```
      Both returned 200 with collection metadata:
      ```json
      {"db_name":"store","db_uuid":"...","scope_name":"operations","collection_name":"orders","doc_count":0,"update_seq":0,"committed_update_seq":0}
      ```
      (`scope_name`/`collection_name` in the response confirm the dotted
      config key was parsed correctly, not just accepted silently.)
- [x] Index creation - **confirmed not possible over REST, conclusively,
      not just "didn't find a way"**:
      1. Set `enable_adhoc_queries: true` (done, in the config above).
      2. `POST /{keyspace}/_query` with body `{"query": "<SQL++>"}` is the
         correct ad-hoc call (`"statement"` as the field name - my first
         guess - errors with `"query is missing"`; `"query"` is right).
      3. Every `CREATE INDEX ...` variant tried failed identically:
         `"Invalid SQL++ query: N1QL syntax error near character 14"`
         (character 14 is exactly where `CREATE INDEX ` ends).
      4. **Isolated definitively**: posted a bare `{"query": "CREATE"}`
         and separately `{"query": "SELECT 1"}` (no `FROM`) - both
         produced the *identical* `"N1QL error: missing the FROM clause"`.
         That proves `CREATE` isn't a recognized statement keyword at all
         in this grammar - it's a SELECT-only query engine, confirmed by
         contradiction rather than assumed from a doc gap.
      5. Plain `SELECT` queries work correctly once addressed right - the
         collection is implicit from the URL path, so `FROM` uses a
         literal underscore, not the dotted collection name:
         ```bash
         curl -u admin:'<password>' -XPOST http://localhost:59840/store.operations.orders/_query \
           --json '{"query": "SELECT META().id FROM _ LIMIT 5"}'
         # => []
         ```
      **Conclusion, per this story's own pre-agreed fallback (at the time)**:
      ships without `idx_orders_store_status` - an explicit, accepted
      demo-scale tradeoff (same posture `scripts/setup_capella.py` already
      takes for its own primary indexes), not a silently-skipped gap. This
      is about the **REST DDL path specifically** and stays accurate as a
      historical finding - `CREATE INDEX` over `_query` genuinely doesn't
      work. It's no longer the end of the story, though: indexes turned
      out to be reachable a different way (static config, not REST) - see
      this story's "Open questions / risks" section, resolved 2026-08-26.
- [x] Provisioning is config-declared (the `collections`/
      `enable_adhoc_queries` additions to `config.json`) and documented as
      exact, re-runnable commands in `edge-server/README.md` - no
      per-collection UI clicking (there isn't one for Edge Server anyway).
- [x] Re-running provisioning after it's already been done doesn't error -
      the container was restarted multiple times across this story's
      testing (config edits + index experiments) with `create: true` and
      already-existing collections each time; no errors, no duplication.

## Out of scope

- `catalog`, `people`, `inventory` scopes/collections - not needed locally;
  order line items already snapshot item name/size/customizations at order
  time (see `docs/data-model.md`), so the label station never needs a menu
  lookup.
- Any data migration/backfill logic - story 3's replication is what
  populates this, not this story.

## Technical notes

- Keyspace addressing locally is `database.scope.collection`, **confirmed**
  literal-dotted in the URL path (e.g. `store.operations.orders`) - not
  `store/operations.orders` or any other separator.
- SQL++ query bodies target a keyspace **implicitly via the URL path**, so
  the `FROM` clause inside the query itself uses a literal underscore
  (`FROM _`), not the collection's dotted name again - confirmed by the
  fact that repeating the dotted name in `FROM` fails with `"not a valid
  collection name"`, while `FROM _` succeeds.

## Open questions / risks

- ~~If a real performance need for the index shows up later..., the next
  thing to check is whether Couchbase Lite's native SDK-level
  index-creation API is reachable some other way than SQL++ DDL over
  REST~~ - **resolved 2026-08-26**: yes. Edge Server's config schema
  (`config_schema.json`) has a per-collection `"indexes"` property -
  `{"<indexName>": "<SQL++ field-list expression>"}` - declared statically
  in `config.json`, applied when the database opens. Confirmed working
  against the live instance: added indexes to all 6 collections the app
  actually queries via ad-hoc SQL++ (`menu_items`, `modifiers`,
  `employees`, `customers`, `orders`, `order_status_events` - matching
  each one's real `WHERE`/`ORDER BY` fields in `webapp/src/views/*.jsx`),
  restarted, confirmed clean startup (no errors) and every affected query
  still returns `200`. **One boundary honestly unconfirmed**: the ad-hoc
  `_query` endpoint has no `EXPLAIN` support either (`400`, same "N1QL
  syntax error" family as the original DDL finding), so there's no way to
  directly prove the query planner is *using* the index rather than just
  accepting the config key - "the config is valid and doesn't break
  anything" is confirmed; "the planner uses it" is not, and isn't
  overclaimed here. See `edge-server/README.md`'s Story 2 section for the
  full transcript.
