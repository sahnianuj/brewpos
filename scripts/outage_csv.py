#!/usr/bin/env python3
"""
Stories 4 and 9: export the outage run for the slide 20 chart. For one store, orders per minute counted by when they
were MADE (sales_per_store_minute) and by when they ARRIVED at Confluent, from the HQ bridge's snapshot.

    make outage-csv                 # store 10492 -> measurements/outage-run-<UTC date>.csv
    make outage-csv STORE=20873

Needs `make hq` running. Every minute between the store's first and last order of the day is listed, zeros included.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    store = sys.argv[1] if len(sys.argv) > 1 else "10492"
    try:
        with urllib.request.urlopen("http://localhost:8600/hq/snapshot", timeout=10) as r:
            snap = json.load(r)
    except Exception as e:
        sys.exit(f"The HQ bridge isn't answering ({e}) - run: make hq")
    made = {r["minute"]: r["orders"] for r in snap["sales"] if r["store_id"] == store}
    arrived = {a["minute"]: a["orders"] for a in snap["arrivals"] if a["store_id"] == store}
    keys = sorted(set(made) | set(arrived))
    if not keys:
        sys.exit(f"No orders today for store {store}.")
    parse = lambda m: dt.datetime.fromisoformat(m.replace("Z", "+00:00"))
    t, end = parse(keys[0]), parse(keys[-1])
    out = ROOT / "measurements" / f"outage-run-{t.date().isoformat()}-{store}.csv"
    out.parent.mkdir(exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["minute_utc", "orders_by_when_made", "orders_by_when_arrived"])
        while t <= end:
            k = t.isoformat().replace("+00:00", "Z")
            w.writerow([k, made.get(k, 0), arrived.get(k, 0)])
            t += dt.timedelta(minutes=1)
    print(f"Wrote {out.relative_to(ROOT)}: {sum(made.values())} orders by when made, {sum(arrived.values())} by when arrived")
    return 0


if __name__ == "__main__":
    sys.exit(main())
