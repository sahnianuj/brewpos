#!/usr/bin/env python3
"""
Creates the store-level App User Edge Server itself authenticates as -
edge-demo-release story 3 (docs/stories/edge-demo-release/03-connect-edge-server-to-capella-upstream.md).

A dedicated credential on the single `pos` App Endpoint (all 8 collections
now live in one scope - see app/db.py's module docstring for why this was
collapsed from 4 scopes/4 endpoints), scoped to store 10492 only. Distinct
from APP_SERVICES_USERNAME (that's the old browser-direct app's shared demo
credential; this is the store's own Edge Server identity - one credential
per store, per docs/edge-server-design.md §2).

Reuses assign_app_service_channels.py's admin_url_for_scope()/put_user()
rather than reimplementing the Admin API call - same PUT
https://{host}:4985/{endpointName}/_user/{username} shape, same auth
posture (same two things to have ready: your current IP in this App
Service's Settings > Allowed IP list, and an admin-capable credential).

Usage:
    python scripts/create_edge_server_upstream_user.py                 # do it
    python scripts/create_edge_server_upstream_user.py --dry-run        # preview only
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from scripts.assign_app_service_channels import SAMPLES_DIR, SCOPE, admin_url_for_scope, put_user

# Fixed per this repo's seeded store (10492) - not derived from
# data/samples/stores.json the way assign_app_service_channels.py computes
# the shared demo credential's channels, since this credential is scoped
# to exactly one store by design (§2's "one credential per store" model),
# not "every seeded store."
STORE_ID = "10492"
STORE_CHANNELS = [f"store-{STORE_ID}", f"store-{STORE_ID}-espresso", f"store-{STORE_ID}-warming"]
STAFF_CHANNELS = [f"store-{STORE_ID}-staff", f"store-{STORE_ID}-espresso", f"store-{STORE_ID}-warming"]


def load(name: str) -> list[dict]:
    path = SAMPLES_DIR / f"{name}.json"
    return json.loads(path.read_text()) if path.exists() else []


def compute_channels() -> dict[str, list[str]]:
    """Store-10492-scoped equivalent of assign_app_service_channels.py's
    compute_channels() - same shape, but narrowed to this one store instead
    of every seeded store, since this credential is Edge Server's own
    store-scoped identity, not the old shared multi-store demo credential.
    Customer channels are narrowed to customers whose homeStoreId is this
    store - not every seeded customer - to keep that scoping honest."""
    customers = load("customers")
    customer_channels = sorted(
        f"user-{c['customerId']}" for c in customers if c.get("homeStoreId") == STORE_ID
    )
    order_channels = sorted(set(STORE_CHANNELS) | set(customer_channels))

    return {
        "stores": STORE_CHANNELS,
        "menu_items": ["public-menu"],
        "modifiers": ["public-menu"],
        "employees": STAFF_CHANNELS,
        "customers": customer_channels,
        "orders": order_channels,
        "order_status_events": order_channels,
        "stock_levels": STORE_CHANNELS,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="print what would be sent, make no network calls")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.app_services_base_url:
        raise SystemExit("APP_SERVICES_BASE_URL isn't set in .env - see sync-gateway/app-services-setup.md §4.")

    username = settings.edge_server_upstream_username
    password = settings.edge_server_upstream_password
    if not username or not password:
        raise SystemExit(
            "Need EDGE_SERVER_UPSTREAM_USERNAME/EDGE_SERVER_UPSTREAM_PASSWORD set in .env."
        )

    admin_username = settings.effective_admin_username
    admin_password = settings.effective_admin_password

    channels_by_collection = compute_channels()
    admin_url = admin_url_for_scope(settings.app_services_base_url, SCOPE)

    print(f"Creating App User '{username}' on the '{SCOPE}' App Endpoint, scoped to store {STORE_ID}:\n")
    for collection, chans in channels_by_collection.items():
        print(f"  {collection}: {chans}")
    put_user(admin_url, username, password, channels_by_collection, admin_username, admin_password, args.dry_run)

    if args.dry_run:
        print("\nDry run only - nothing was sent. Re-run without --dry-run to apply.")
    else:
        print("\nDone. This is Edge Server's credential for its single `replications` entry (story 3) -")
        print("not any device's local credential (that's story 4's per-role users.json entries,")
        print("a separate layer.)")


if __name__ == "__main__":
    main()
