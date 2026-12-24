#!/usr/bin/env python3
"""
Story 9: pre-flight check for the Act 1 + Act 2 demo. Run it an hour before, and again just before going on.

    make demo-preflight

Checks, in pipeline order: Edge Server and its replication to Capella, the Couchbase source connector, the three
Flink statements, the HQ bridge, store 20873's background traffic, and how far the Tableflow Iceberg table is behind.
Prints OK / WARN / FAIL per line and exits 1 on any FAIL. Never prints a secret.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

STATEMENTS = ["brewpos-orders-shape", "brewpos-sales-per-minute", "brewpos-store-alerts"]
BRIDGE = "http://localhost:8600"
TRAFFIC_STORE = "20873"
results: list[str] = []


def report(level: str, what: str, detail: str) -> None:
    results.append(level)
    print(f"{level:<5} {what:<22} {detail}")


def edge() -> None:
    import edge_wan
    try:
        tasks = [t for t in edge_wan.tasks() if str(t.get("status", "")).lower() != "stopped"]
    except SystemExit as e:
        return report("FAIL", "Edge Server", str(e))
    if not tasks:
        return report("FAIL", "Edge Server", "replication to Capella is stopped (the store is offline) - run: make online")
    bad = [t for t in tasks if t.get("error")]
    if bad:
        return report("WARN", "Edge Server", f"replication {bad[0].get('status')}: {bad[0]['error']}")
    report("OK", "Edge Server", f"replication {tasks[0].get('status')}")


def connector() -> None:
    import confluent as c
    env = c.read_env()
    _, auth = c.auth_header(env)
    env_id, cluster = c.resolve_cluster(env)
    conns = c.get(f"/connect/v1/environments/{env_id}/clusters/{cluster}/connectors?expand=status", auth)
    info = conns.get("brewpos-orders-source")
    if not info:
        return report("FAIL", "Connector", "brewpos-orders-source not found - run: make confluent-up")
    st = info.get("status", {})
    state = st.get("connector", {}).get("state", "?")
    tasks = [t.get("state", "?") for t in st.get("tasks", [])]
    level = "OK" if state == "RUNNING" and tasks and all(t == "RUNNING" for t in tasks) else "FAIL"
    report(level, "Connector", f"brewpos-orders-source {state}, tasks {', '.join(tasks) or 'none'}")


def flink() -> None:
    import flink as f
    client = f.Flink(f.settings())
    phases = {s.get("name"): s.get("status", {}).get("phase") for s in client.call("GET", "?page_size=100").get("data", [])}
    for name in STATEMENTS:
        phase = phases.get(name, "missing")
        report("OK" if phase == "RUNNING" else "FAIL", "Flink", f"{name} {phase}")


def bridge_get(path: str) -> dict:
    with urllib.request.urlopen(BRIDGE + path, timeout=10) as r:
        return json.load(r)


def bridge() -> dict | None:
    try:
        h = bridge_get("/hq/health")
    except Exception as e:
        report("FAIL", "HQ bridge", f"not answering on {BRIDGE} ({e}) - run: make hq")
        return None
    if not (h.get("consumer_alive") and all(h.get("topics_assigned", {}).values())):
        report("FAIL", "HQ bridge", f"consumer not ready: {h}")
        return None
    lag = sum(h.get("lag", {}).values())
    report("OK" if lag < 50 else "WARN", "HQ bridge", f"consuming, lag {lag}")
    return bridge_get("/hq/snapshot")


def traffic(snap: dict) -> dt.datetime | None:
    store = next((s for s in snap["stores"] if s["store_id"] == TRAFFIC_STORE), None)
    if not store or not store.get("last_order_at"):
        report("FAIL", "Store 20873 traffic", "no orders today - start it: make hq (starts the bridge and this traffic)")
        return None
    last = dt.datetime.fromisoformat(store["last_order_at"].replace("Z", "+00:00"))
    age = (dt.datetime.now(dt.timezone.utc) - last).total_seconds()
    if age > 120:
        report("FAIL", "Store 20873 traffic", f"last order {age / 60:.0f} min ago - its orders go through the App Endpoint: "
               "is it paused? Is the simulator running (tail hq/traffic.log; make hq starts it)?")
    else:
        report("OK", "Store 20873 traffic", f"last order {age:.0f} s ago")
    return last


def tableflow(last_live: dt.datetime | None) -> None:
    import finance_query as fq
    try:
        con, _ = fq.connect()
        newest = con.execute(f"SELECT timezone('UTC', max(created_at)) FROM orders WHERE store_id = '{TRAFFIC_STORE}'").fetchone()[0]
    except Exception as e:
        return report("FAIL", "Tableflow", f"can't read the orders Iceberg table: {e}")
    if newest is None:
        return report("FAIL", "Tableflow", "the Iceberg table has no orders")
    newest = newest.replace(tzinfo=dt.timezone.utc)
    behind = ((last_live or dt.datetime.now(dt.timezone.utc)) - newest).total_seconds() / 60
    report("OK" if behind <= 10 else "WARN", "Tableflow", f"Iceberg table {max(behind, 0):.1f} min behind the live stream")


def main() -> int:
    edge()
    for check in (connector, flink):
        try:
            check()
        except SystemExit as e:
            report("FAIL", check.__name__.capitalize(), str(e))
        except Exception as e:
            report("FAIL", check.__name__.capitalize(), f"{type(e).__name__}: {e}")
    snap = bridge()
    last = traffic(snap) if snap else None
    tableflow(last)
    fails = results.count("FAIL")
    print(f"\n{'READY' if not fails else f'NOT READY: {fails} check(s) failed'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
