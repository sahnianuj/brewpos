#!/usr/bin/env python3
"""
Feeds a steady stream of new orders straight into Capella Server, for a
live demo where you want the KDS screens / pickup board / manager
dashboard (all synced live via Capella App Services now - see
app/static/js/cbl/) to keep getting new activity without you manually
placing every order in the Register UI.

Writes via the same order_service.create_order() the app used to expose
over HTTP - that API is gone now that the live app talks to App Services
directly (see app/static/js/cbl/), so this script writes straight to
Capella Server via the Couchbase Python SDK instead, exactly like
generate_orders.py. Capella then syncs each write down to App Services,
and from there to every open browser tab, live.

--via-app-services (what `make hq` uses for store 20873, Act 2): every WRITE
goes through the App Endpoint's REST API instead - the order, its status
events and the stock decrements - exactly the path a store with no Edge
Server has. So pausing the App Endpoint stops this store's orders as well
as its heartbeat (scripts/store_heartbeat.py): its Head Office tile goes
QUIET *and* its sales stop, and on Resume it comes BACK with 0 orders to
catch up, because a cloud-only register can't sell while the link is down.
A failed write is logged and that order is lost, not queued: the contrast
with store 10492, whose Edge Server keeps selling offline and syncs later.
Order ids are client-generated (ORD-20873-<timestamp>-<suffix>), the same
scheme as the browser/Edge Server app (webapp/src/edge/ids.js), because the
SDK's atomic counter would itself be a write straight to Capella. Catalog,
customer and employee READS still use the SDK: that's the register's
cached menu, and it doesn't decide whether a sale reaches head office.

Requires the catalog to already be seeded - run scripts/seed_data.py first.

Usage:
    python scripts/simulate_traffic.py
    python scripts/simulate_traffic.py --store 20873 --interval 5 --via-app-services
    python scripts/simulate_traffic.py --store 10492 --interval 4
    python scripts/simulate_traffic.py --auto-advance   # also plays barista/pickup for you
    python scripts/simulate_traffic.py --auto-advance --start-delay 2 --prep-delay 5 --pickup-delay 8
"""
from __future__ import annotations

import argparse
import base64
import copy
import datetime as dt
import json
import random
import string
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import db
from app.models import CustomizationIn, OrderCreateRequest, OrderLineItemIn
from app.repositories import catalog_repo, customer_repo, inventory_repo, order_repo
from app.services import order_service

# A write through the App Endpoint failed: its link is down (paused, 503, allowlist, network).
LINK_ERRORS = (urllib.error.URLError, OSError, TimeoutError)


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')}  {msg}", flush=True)


class AppEndpoint:
    """Documents in the `pos` App Endpoint over its public REST API, as the demo App User (APP_SERVICES_USERNAME),
    who has the store's channels on orders, order_status_events and stock_levels. Keeps each doc's last _rev; on a
    409 it reads the current _rev and retries once."""

    def __init__(self, base: str, user: str, password: str) -> None:
        self.base, self.revs, self.lock = base, {}, threading.Lock()
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    def _url(self, collection: str, key: str) -> str:
        return f"{self.base}/pos.pos.{collection}/{urllib.parse.quote(key, safe=':')}"

    def _call(self, method: str, url: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None)
        req.add_header("Authorization", self.auth)
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.load(r)

    def get(self, collection: str, key: str) -> dict | None:
        try:
            doc = self._call("GET", self._url(collection, key))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise
        with self.lock:
            self.revs[(collection, key)] = doc.get("_rev")
        return doc

    def put(self, collection: str, key: str, body: dict) -> None:
        body = {k: v for k, v in body.items() if not k.startswith("_")}
        for attempt in range(2):
            rev = self.revs.get((collection, key))
            try:
                res = self._call("PUT", self._url(collection, key), {**body, **({"_rev": rev} if rev else {})})
                with self.lock:
                    self.revs[(collection, key)] = res.get("rev")
                return
            except urllib.error.HTTPError as e:
                if e.code != 409 or attempt:
                    raise
                if self.get(collection, key) is None:
                    self.revs.pop((collection, key), None)


def use_app_services(store_id: str) -> None:
    """Point order_service's writes at the App Endpoint (see the module docstring). order_service calls
    order_repo / inventory_repo through the module, so replacing these functions reroutes every write it makes;
    order_service itself (pricing, tax, line items, lifecycle rules) is unchanged."""
    import store_heartbeat as hb  # .env parsing and the App Endpoint's REST host, shared with the heartbeats

    e = hb.env()
    for k in ("APP_SERVICES_BASE_URL", "APP_SERVICES_USERNAME", "APP_SERVICES_PASSWORD"):
        if not e.get(k):
            raise SystemExit(f"{k} is blank in .env")
    rest = AppEndpoint(hb.app_services_rest_base(e["APP_SERVICES_BASE_URL"]),
                       e["APP_SERVICES_USERNAME"], e["APP_SERVICES_PASSWORD"])
    orders: OrderedDict[str, dict] = OrderedDict()  # orderId -> doc (with _key), the last 500, for --auto-advance
    event_counts: dict[str, int] = {}

    def next_sequence(_store_id: str, _date_str: str) -> str:
        # Client-generated, like webapp/src/edge/ids.js: "<UTC timestamp to the ms>-<4 random chars>".
        ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%f")[:-3]
        return f"{ts}-{''.join(random.choices(string.ascii_lowercase + string.digits, k=4))}"

    def order_key(sid: str, _date_str: str, seq: str) -> str:
        return f"order::{sid}::{seq.replace('-', '::', 1)}"   # order::20873::20261220T230512123::a1b2

    def save_order(key: str, doc: dict) -> None:
        rest.put("orders", key, doc)
        orders[doc["orderId"]] = {**doc, "_key": key}
        orders.move_to_end(doc["orderId"])
        while len(orders) > 500:
            orders.popitem(last=False)

    def get_order_by_order_id(order_id: str) -> dict | None:
        doc = orders.get(order_id)
        return copy.deepcopy(doc) if doc else None

    def insert_event(key: str, doc: dict) -> None:
        rest.put("order_status_events", key, doc)
        event_counts[doc["orderId"]] = event_counts.get(doc["orderId"], 0) + 1

    def list_events_for_order(order_id: str) -> list:
        # order_service only counts them, to number the next event (event::<orderId>::002).
        return [None] * event_counts.get(order_id, 0)

    def decrement_stock(sid: str, ingredient_id: str, amount: int) -> None:
        if amount <= 0:
            return
        key = f"stock::{sid}::{ingredient_id}"
        for attempt in range(3):
            doc = rest.get("stock_levels", key)
            if not doc or not isinstance(doc.get("quantityOnHand"), (int, float)):
                return  # not tracked for this store: same no-op as inventory_repo
            doc["quantityOnHand"] -= amount
            try:
                return rest.put("stock_levels", key, doc)
            except urllib.error.HTTPError as ex:
                if ex.code != 409 or attempt == 2:
                    raise

    order_repo.next_sequence = next_sequence
    order_repo.order_key = order_key
    order_repo.create_order = save_order
    order_repo.save_order = save_order
    order_repo.get_order_by_order_id = get_order_by_order_id
    order_repo.insert_event = insert_event
    order_repo.list_events_for_order = list_events_for_order
    inventory_repo.decrement_stock = decrement_stock
    log(f"Store {store_id}: every write goes through the App Endpoint ({rest.base}, as {e['APP_SERVICES_USERNAME']})")


def random_items(menu_items: list[dict], modifiers_by_type: dict) -> list[OrderLineItemIn]:
    beverages = [m for m in menu_items if m["category"] == "BEVERAGE"]
    foods = [m for m in menu_items if m["category"] == "FOOD"]

    picks = [random.choice(beverages)]
    if random.random() < 0.55:
        picks.append(random.choice(foods))

    items = []
    for menu_item in picks:
        size = random.choice(menu_item["availableSizes"])
        customizations = []
        for c_type in menu_item.get("allowedCustomizations", []):
            if random.random() < 0.35:
                options = modifiers_by_type.get(c_type, [])
                if options:
                    mod = random.choice(options)
                    customizations.append(CustomizationIn(type=c_type, value=mod["value"]))
        items.append(OrderLineItemIn(itemId=menu_item["itemId"], size=size, quantity=1, customizations=customizations))
    return items


def _jitter(delay: float) -> float:
    """+/-40% around `delay` so concurrently-cooking orders don't all tick
    over in lockstep - looks more like a real store on the KDS/pickup
    screens."""
    return random.uniform(delay * 0.6, delay * 1.4)


def run_item_lifecycle(order_id: str, item: dict, args: argparse.Namespace) -> None:
    """One line item's trip across its KDS station: QUEUED -> IN_PREPARATION
    ("Start") -> READY ("Ready"), each transition after a jittered delay -
    guaranteed to happen (not a coin flip), so the KDS screen always shows
    the ticket actually move through both states instead of sometimes
    freezing in QUEUED or jumping straight to done."""
    actor = "barista_442" if item["station"] == "ESPRESSO_BAR" else "warm_339"

    time.sleep(_jitter(args.start_delay))
    try:
        order_service.advance_line_item(order_id, item["lineItemId"], "IN_PREPARATION", actor)
    except ValueError:
        pass  # order already moved on (e.g. cancelled) - nothing to advance
    except LINK_ERRORS:
        return  # App Endpoint down (--via-app-services): this ticket stays where it is

    time.sleep(_jitter(args.prep_delay))
    try:
        order_service.advance_line_item(order_id, item["lineItemId"], "READY", actor)
    except (ValueError, *LINK_ERRORS):
        pass


def run_order_lifecycle(order: dict, args: argparse.Namespace) -> None:
    """Plays out one order's whole life in the background, independent of
    the main loop's order-placing cadence: every line item's station works
    in parallel (mirrors the espresso bar and warming station being
    independent in real life), and once every item is READY - which bumps
    the order itself to READY and puts it on the pickup board, see
    order_service.advance_line_item() - the order sits there for
    `--pickup-delay` seconds before being marked COMPLETED, the same way a
    customer eventually walks up and grabs their drink."""
    order_id = order["orderId"]
    station_threads = [
        threading.Thread(target=run_item_lifecycle, args=(order_id, item, args), daemon=True)
        for item in order["items"]
    ]
    for t in station_threads:
        t.start()
    for t in station_threads:
        t.join()

    time.sleep(_jitter(args.pickup_delay))
    try:
        # No employee actor - this mirrors a customer collecting their own
        # order off the pickup board, not a staff action.
        order_service.complete_order(order_id, None)
    except (ValueError, *LINK_ERRORS):
        pass  # e.g. already cancelled out of band, or the App Endpoint is down


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", default="10492")
    parser.add_argument("--interval", type=float, default=5.0, help="seconds between orders")
    parser.add_argument(
        "--auto-advance",
        action="store_true",
        help="also play out each order's KDS (Start -> Ready) and pickup-board lifecycle in the background",
    )
    parser.add_argument(
        "--start-delay", type=float, default=3.0,
        help="avg seconds from QUEUED to IN_PREPARATION ('Start') on the KDS (--auto-advance only)",
    )
    parser.add_argument(
        "--prep-delay", type=float, default=7.0,
        help="avg seconds from IN_PREPARATION to READY on the KDS (--auto-advance only)",
    )
    parser.add_argument(
        "--pickup-delay", type=float, default=12.0,
        help="avg seconds an order sits READY on the pickup board before being marked picked up (--auto-advance only)",
    )
    parser.add_argument(
        "--via-app-services", action="store_true",
        help="write every order through the App Endpoint's REST API (a store with no Edge Server); see the module docstring",
    )
    args = parser.parse_args()

    db.connect()
    if args.via_app_services:
        use_app_services(args.store)

    store = catalog_repo.get_store(args.store)
    if not store:
        raise SystemExit(f"Store {args.store} not found - run scripts/seed_data.py first.")

    menu_items = catalog_repo.list_menu_items()
    modifiers = catalog_repo.list_modifiers()
    modifiers_by_type: dict[str, list[dict]] = {}
    for m in modifiers:
        modifiers_by_type.setdefault(m["modifierType"], []).append(m)

    customers = customer_repo.list_customers()
    cashiers = [e for e in customer_repo.list_employees(args.store) if e["role"] == "CASHIER"]

    print(f"Simulating traffic for store {args.store} (Ctrl+C to stop)\n", flush=True)
    down_since, lost = None, 0  # --via-app-services: when the App Endpoint started failing, orders not taken since
    try:
        while True:
            customer = random.choice(customers) if customers and random.random() < 0.4 else None
            employee = random.choice(cashiers) if cashiers and random.random() < 0.6 else None

            req = OrderCreateRequest(
                storeId=args.store,
                customerId=customer["customerId"] if customer else None,
                employeeId=employee["employeeId"] if employee else None,
                channelOrigin="POS_REGISTER_1" if employee else "MOBILE_APP",
                paymentMethod=random.choice(["BREW_CARD", "CREDIT_CARD", "APPLE_PAY", "CASH"]),
                items=random_items(menu_items, modifiers_by_type),
            )
            try:
                order = order_service.create_order(req)
            except LINK_ERRORS as ex:
                if isinstance(ex, urllib.error.HTTPError) and ex.code in (401, 403):
                    # Not an outage: the App User can't write this store's docs (no store-<id> channel on pos.orders /
                    # order_status_events / stock_levels). Stop loudly rather than look like a paused endpoint.
                    raise SystemExit(f"App Endpoint refused the write ({ex.code}): APP_SERVICES_USERNAME needs the "
                                     f"store-{args.store} channel - run scripts/assign_app_service_channels.py")
                # The register can't reach the cloud and there's no Edge Server to hold the sale: it's lost.
                if down_since is None:
                    down_since = time.strftime("%H:%M:%S")
                    log(f"DOWN  App Endpoint unreachable, orders not taken: {type(ex).__name__}: {ex}"[:200])
                lost += 1
                time.sleep(args.interval)
                continue
            if down_since is not None:
                log(f"UP    App Endpoint back (down since {down_since}, {lost} order(s) not taken)")
                down_since, lost = None, 0
            print(f"  placed {order['orderId']}  total={order['total']}", flush=True)
            if args.auto_advance:
                threading.Thread(target=run_order_lifecycle, args=(order, args), daemon=True).start()

            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
