# Data Model

Bucket: **`brew`** — 1 scope (`pos`), 8 collections.

```
brew
└── pos
    ├── stores               (managed by store managers, low write volume)
    ├── menu_items
    ├── modifiers
    ├── employees            (staff + loyalty profiles)
    ├── customers
    ├── orders               (the hot path - every order touches this)
    ├── order_status_events
    └── stock_levels         (per-store stock, decremented on order)
```

**Revision note**: this used to be 4 scopes (`catalog`/`people`/
`operations`/`inventory`), grouping collections by lifecycle/ownership.
Collapsed to one scope so Edge Server (which now sits in front of the
*entire* app, not just one label-printing device - see
`docs/edge-server-design.md` and the edge-demo-release epic) only needs a
single App Endpoint and a single `replications` entry instead of 4 - App
Services ties one App Endpoint to exactly one scope, so 4 scopes meant 4
endpoints, 4 credentials, and a 4x-repeated `edge-server/etc/config.json`.
Access control is unaffected by this: it was always collection-level (both
in App Services' channel-per-collection sync functions and in Edge Server's
own local `access` permission map), never scope-level - so nothing about
*who can read/write what* changed, only how many endpoints/replications
blocks it takes to express it.

## Entity-relationship overview

```
   store (1) ────────< orders (N)                store (1) ──< employees (N)
     │                    │  │                     │
     │                    │  └───< order_status_events (N)
     │                    │
     │                    └──── customer (N:1, optional - guest orders have none)
     │
     └──────────────────────────────────────< stock_levels (N)

   menu_item (1) ───────< order.items[] (N)      menu_item.recipe.ingredients[]
                                                        │  (ingredientId)
   modifier (1) ────< order.items[].customizations[]   │
        (matched by type+value,                        ▼
         extraCharge snapshotted onto the line)   stock_levels (matched by ingredientId, storeId)
```

Two relationship styles are deliberately mixed, which is worth calling out
in a demo:

- **Reference + snapshot** (`orders.items[].itemId` → `menu_items`,
  `orders.items[].customizations[].value` → `modifiers`): the order keeps
  the foreign key *and* copies the name/price at order time, so a later
  menu price change never rewrites history.
- **Live lookup** (`stock_levels` decremented from `menu_items.recipe`
  at order time): inventory is mutated, not snapshotted, because it's
  meant to reflect current reality.

## Collections

### `pos.stores` — key `store::{storeId}`
```json
{
  "type": "store",
  "storeId": "10492",
  "name": "Market St & 5th Ave",
  "address": { "line1": "845 Market St", "city": "San Francisco", "state": "CA", "postalCode": "94103", "country": "US" },
  "timeZone": "America/Los_Angeles",
  "isActive": true,
  "stations": ["ESPRESSO_BAR", "WARMING_STATION"],
  "channels": ["store-10492"]
}
```

### `pos.menu_items` — key `menu_item::{itemId}`
```json
{
  "type": "menu_item",
  "itemId": "DRINK_001",
  "name": "Caffe Latte",
  "category": "BEVERAGE",
  "station": "ESPRESSO_BAR",
  "availableSizes": ["TALL", "GRANDE", "VENTI"],
  "sizePricing": { "TALL": 4.45, "GRANDE": 4.95, "VENTI": 5.45 },
  "recipe": {
    "baseEspressoShots": { "TALL": 1, "GRANDE": 2, "VENTI": 2 },
    "ingredients": [
      { "ingredientId": "ESPRESSO_BEANS", "unit": "SHOT", "qtyBySize": { "TALL": 1, "GRANDE": 2, "VENTI": 2 } },
      { "ingredientId": "WHOLE_MILK", "unit": "OZ", "qtyBySize": { "TALL": 6, "GRANDE": 8, "VENTI": 10 } }
    ]
  },
  "allowedCustomizations": ["MILK_TYPE", "SYRUP", "ESPRESSO_SHOTS", "TOPPING"],
  "image": "/menu/DRINK_001.webp",
  "isActive": true
}
```
`recipe.ingredients[].ingredientId` is the link into `pos.stock_levels`.
`image` is a path the web app serves from `webapp/public/menu/` — only
the path is stored, never the image bytes, so documents stay small and
Edge Server doesn't replicate images. Optional: an item without it shows a
coloured name tile. See the README's "Menu images" section.

### `pos.modifiers` — key `modifier::{modifierId}`
```json
{
  "type": "modifier",
  "modifierId": "MILK_OAT",
  "modifierType": "MILK_TYPE",
  "label": "Oat Milk",
  "value": "OAT_MILK",
  "extraCharge": 0.8,
  "applicableCategories": ["BEVERAGE"]
}
```

### `pos.employees` — key `employee::{employeeId}`
```json
{
  "type": "employee",
  "employeeId": "barista_442",
  "displayName": "Casey Kim",
  "storeId": "10492",
  "role": "BARISTA",
  "assignedStation": "ESPRESSO_BAR",
  "isActive": true,
  "channels": ["store-10492-espresso", "store-10492-staff"]
}
```

### `pos.customers` — key `customer::{customerId}`
```json
{
  "type": "customer",
  "customerId": "cust_99214",
  "displayName": "Jordan Lee",
  "homeStoreId": "10492",
  "loyalty": { "tier": "GOLD", "starsBalance": 312, "starsToNextReward": 13 },
  "paymentMethods": [{ "type": "BREW_CARD", "cardId": "SC-4471-8823", "balance": 42.1, "isDefault": true }],
  "channels": ["user-cust_99214"]
}
```

### `pos.orders` — key `order::{storeId}::{yyyyMMdd}::{seq}`
```json
{
  "type": "order",
  "orderId": "ORD-10492-8801",
  "storeId": "10492",
  "customerId": "cust_99214",
  "employeeId": "cashier_128",
  "channelOrigin": "POS_REGISTER_1",
  "orderStatus": "PAID",
  "payment": { "status": "COMPLETED", "method": "BREW_CARD", "amountPaid": 10.97, "transactionId": "TXN-9981241" },
  "items": [
    {
      "lineItemId": "line_1",
      "itemId": "DRINK_001",
      "name": "Caffe Latte",
      "size": "GRANDE",
      "station": "ESPRESSO_BAR",
      "status": "QUEUED",
      "quantity": 1,
      "customizations": [{ "type": "MILK_TYPE", "value": "OAT_MILK", "label": "Oat Milk", "extraCharge": 0.8 }],
      "unitPrice": 6.65,
      "lineTotal": 6.65
    }
  ],
  "subtotal": 10.1, "tax": 0.87, "total": 10.97,
  "createdAt": "2026-08-12T08:35:00Z", "readyAt": null, "completedAt": null,
  "channels": ["store-10492", "store-10492-espresso", "store-10492-warming", "user-cust_99214"]
}
```
`orderStatus`: `PAID → IN_PREPARATION → READY → COMPLETED` (or
`CANCELLED` at any point before `COMPLETED`). Each `items[].status`:
`QUEUED → IN_PREPARATION → READY` independently per station - the order
only advances once every line item has.

### `pos.order_status_events` — key `event::{orderId}::{seq}`
```json
{
  "type": "order_status_event",
  "eventId": "evt_88010001",
  "orderId": "ORD-10492-8801",
  "storeId": "10492",
  "scope": "ORDER",
  "lineItemId": null,
  "fromStatus": "NEW", "toStatus": "PAID",
  "station": null,
  "actorId": "cashier_128", "actorRole": "CASHIER",
  "timestamp": "2026-08-12T08:35:00Z"
}
```
Append-only audit trail (`scope` is `ORDER` or `LINE_ITEM`). This is the
collection a KDS ticket's history or a "where's my order" screen would
tail.

### `pos.stock_levels` — key `stock::{storeId}::{ingredientId}`
```json
{
  "type": "stock_level",
  "storeId": "10492",
  "ingredientId": "ESPRESSO_BEANS",
  "name": "Espresso Roast Beans",
  "unit": "SHOT",
  "quantityOnHand": 842,
  "reorderThreshold": 150,
  "lastRestockedAt": "2026-08-11T05:00:00Z"
}
```

## Indexes

`scripts/setup_capella.py` creates a primary index on every collection
(fine at demo scale, called out there as not a production pattern) plus
these targeted secondary indexes:

| Index | Collection | Keys | Backs |
|---|---|---|---|
| `idx_orders_store_status` | `pos.orders` | `storeId, orderStatus, createdAt` | KDS queues, pickup board |
| `idx_orders_orderId` | `pos.orders` | `orderId` | Order lookup by orderId |
| `idx_orders_customer` | `pos.orders` | `customerId` | Customer order history |
| `idx_events_orderId` | `pos.order_status_events` | `orderId, timestamp` | Order audit trail |
| `idx_employees_store` | `pos.employees` | `storeId` | Staff roster / KDS login |
| `idx_stock_store` | `pos.stock_levels` | `storeId` | Manager stock view |

The KDS queue query is the one worth reading end to end
(`app/repositories/order_repo.py::list_station_queue`, admin-tooling only
now) - it's a straight `UNNEST` over `orders.items`:

```sql
SELECT o.orderId, o.storeId, o.customerId, o.createdAt, i.*
FROM `brew`.`pos`.`orders` AS o
UNNEST o.items AS i
WHERE o.storeId = $storeId
  AND i.station = $station
  AND i.status IN ["QUEUED", "IN_PREPARATION"]
  AND o.orderStatus IN ["PAID", "IN_PREPARATION"]
ORDER BY o.createdAt
```

The live app runs the local equivalent of this same query inside the
browser - see below.

## Local queries in the browser (Edge Server REST, not Couchbase Lite)

**Revision note**: the app used to run entirely on Couchbase Lite for
JavaScript, each browser tab syncing straight to Capella App Services.
That's gone - Couchbase Lite for JavaScript cannot connect to Edge Server
at all (a documented SDK limitation, see `docs/edge-server-design.md` §3),
and the whole point of this rewrite is for every screen to sit behind Edge
Server, not Capella directly. The live app (`webapp/src/edge/`) now talks
to Edge Server's plain REST API instead: ad-hoc SQL++ queries via
`POST /{keyspace}/_query`, document CRUD via keyspace-addressed `GET`/
`PUT`, and live updates via Edge Server's changes-feed (SSE) rather than a
local `Query.addChangeListener`. See `docs/edge-server-design.md` §1/§3b
and the edge-demo-release story docs for the confirmed REST semantics.

Addressing differs from both the old browser-local convention and the
Server SDK's bucket-qualified one:

- Edge Server's REST query endpoint is addressed by URL path
  (`/store.pos.orders/_query`), and the query body's `FROM` clause uses a
  literal `FROM _` - the collection is already implied by the path, not
  named again inside the query (confirmed empirically against a live Edge
  Server instance - see `edge-server/README.md`'s "Story 2" section).

The Espresso/Warming KDS screens' live query is the direct analog of the
server-side query above, run against Edge Server instead of Capella
directly:

```sql
SELECT META(o).id AS orderKey, o.orderId, o.storeId, o.customerId, o.createdAt, i.*
FROM _ AS o
UNNEST o.items AS i
WHERE o.storeId = $storeId
  AND i.station = $station
  AND i.status IN ["QUEUED", "IN_PREPARATION"]
  AND o.orderStatus IN ["PAID", "IN_PREPARATION"]
ORDER BY o.createdAt
```

Re-run on every relevant changes-feed event (see `webapp/src/edge/query.js`'s
`useLiveQuery` hook) rather than incrementally diffed - the simplest
correct approach for this demo's scale, and the direct replacement for the
old `Query.addChangeListener` live-query pattern.

## Client-generated document ids (Register writes only)

The Server SDK admin path (`order_repo.py::next_sequence`) generates
order/event ids from a centralized atomic KV counter
(`binary().increment()`) - fine for a single seeding script, but wrong for
an offline-first app with many potential concurrent writers (multiple
registers, KDS stations): two offline registers could hand out the same
sequence number.

`webapp/src/edge/ids.js` (ported from the old `app/static/js/cbl/ids.js`,
unchanged - it was already pure, framework-agnostic logic) uses a
different, deliberately incompatible scheme for anything created by the
Register: a sortable timestamp plus a short random suffix, e.g.
`order::10492::20260812T193045123::a1b2` /
`ORD-10492-20260812T193045123-a1b2`. Both schemes coexist in the same
`pos.orders` collection without conflict - they're just two valid
ways to generate a unique key, chosen per write path based on its
concurrency model.
