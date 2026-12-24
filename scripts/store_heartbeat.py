#!/usr/bin/env python3
"""
Sync heartbeats for Head Office's LIVE / QUIET tiles (story 5). Every few seconds this rewrites three documents in
pos.orders, each by a different path, and Couchbase's source connector carries every rewrite into Kafka's orders.raw:

  heartbeat::10492  -> Edge Server (localhost:59840) -> App Services -> Capella   store 10492's real sync path
  heartbeat::20873::<run start>  -> App Endpoint REST API (APP_SERVICES_BASE_URL) -> Capella    store 20873's sync path
  heartbeat::clock  -> straight into Capella with the SDK, bypassing App Services  Flink's clock (see below)

A store's heartbeat reaches orders.raw only while its sync path is up, so flink/05-store-alerts.sql decides LIVE /
QUIET from the heartbeats, not from orders:
  * Pause the App Endpoint in Capella -> both heartbeats stop -> both stores go QUIET.
  * `make offline` (Edge Server's link only) -> only 10492 goes QUIET.
  * Resume / `make online` -> Edge Server pushes 10492's latest heartbeat, the 20873 writes succeed again -> BACK.

Why the clock: Flink's QUIET is a session window on arrival time, and only arriving data moves Flink's clock (the
watermark). With BOTH stores silent nothing would arrive and no alert would ever fire. The clock doc doesn't go
through App Services, so it keeps arriving during an App Services outage and keeps the watermark moving.

Why 20873's doc id carries this run's start time: a heartbeat doc has no channel (sync-gateway/sync-functions.js), so
the App User can't read it back, and rewriting an existing doc needs its current _rev. A restarted process doesn't know
it, so it would get 409 then 403 forever and keep 20873 QUIET. A fresh doc per run needs no _rev. Flink keys on the
`source` field, not the doc id, and each write sets _exp, so a run's doc expires 10 minutes after its last beat.

Edge Server's reconnect: after a failed connection, Edge Server waits 2, 4, 8 ... s before each retry, up to 5
minutes, and that isn't configurable. So after an App Endpoint pause, 10492 would stay QUIET until its next retry,
seconds or minutes after the link is back. When 20873's write shows the App Endpoint answering again and Edge
Server's replication is still offline, this restarts the replication (edge_wan.restart_if_retrying, as `make online`
does), so 10492 reconnects within one beat. A replication stopped with `make offline` is left alone.

Writes that fail (link down) are logged once per outage and retried on the next beat. Run by `make hq` in the
background (log: hq/heartbeat.log); on its own: .venv/bin/python scripts/store_heartbeat.py [--interval 5]
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

EDGE_URL = "http://localhost:59840/store.pos.orders"   # Edge Server REST: {db}.{scope}.{collection}
EDGE_STORE = "10492"
APP_SERVICES_STORE = "20873"


def env() -> dict[str, str]:
    return {k: v.strip() for k, v in re.findall(r"^([A-Z0-9_]+)=(.*)$", (ROOT / ".env").read_text(), re.M)}


class RestDoc:
    """One document kept up to date over a Sync Gateway-style REST API (Edge Server and App Services speak the same
    one): PUT with the last _rev, and on a 409 (someone else's rev, or our first write after a restart) GET the
    current _rev and retry once."""

    def __init__(self, name: str, url: str, user: str, password: str) -> None:
        self.name, self.url, self.rev = name, url, None
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    def _call(self, method: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(self.url, method=method, data=json.dumps(body).encode() if body else None)
        req.add_header("Authorization", self.auth)
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=4) as r:
            return json.load(r)

    def put(self, body: dict) -> None:
        for attempt in range(2):
            try:
                res = self._call("PUT", {**body, **({"_rev": self.rev} if self.rev else {})})
                self.rev = res.get("rev", self.rev)
                return
            except urllib.error.HTTPError as e:
                if e.code != 409 or attempt:
                    raise
                try:
                    self.rev = self._call("GET").get("_rev")
                except urllib.error.HTTPError as g:
                    if g.code != 404:
                        raise
                    self.rev = None


def app_services_rest_base(base_url: str) -> str:
    # APP_SERVICES_BASE_URL is the wss:// sync URL without the endpoint name; REST is the same host over https.
    u = urllib.parse.urlparse(base_url)
    scheme = "https" if u.scheme in ("wss", "https") else "http"
    return f"{scheme}://{u.netloc}"


APP_SERVICES_EXPIRY = 600  # seconds: an old run's heartbeat doc expires 10 minutes after its last beat


def app_services_doc_url(base_url: str, run_id: str) -> str:
    # {endpoint}.{scope}.{collection}/{doc id}; run_id = this process's start time (see the module docstring)
    return f"{app_services_rest_base(base_url)}/pos.pos.orders/heartbeat::{APP_SERVICES_STORE}::{run_id}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--interval", type=float, default=5.0, help="seconds between beats (QUIET fires after 30 s)")
    args = parser.parse_args()

    e = env()
    for k in ("EDGE_SERVER_ADMIN_PASSWORD", "APP_SERVICES_BASE_URL", "APP_SERVICES_USERNAME", "APP_SERVICES_PASSWORD"):
        if not e.get(k):
            sys.exit(f"{k} is blank in .env")
    edge = RestDoc(f"{EDGE_STORE} via Edge Server", f"{EDGE_URL}/heartbeat::{EDGE_STORE}",
                   "admin", e["EDGE_SERVER_ADMIN_PASSWORD"])
    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    cloud = RestDoc(f"{APP_SERVICES_STORE} via App Services", app_services_doc_url(e["APP_SERVICES_BASE_URL"], run_id),
                    e["APP_SERVICES_USERNAME"], e["APP_SERVICES_PASSWORD"])

    import edge_wan  # Edge Server's replication task: see "Edge Server's reconnect" above
    from app import db  # the Capella SDK connection, as simulate_traffic.py uses
    clock = db.collection("pos", "orders")

    def beat(source: str) -> dict:
        return {"type": "heartbeat", "source": source,
                "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"}

    writers = [
        (edge.name, lambda: edge.put(beat(EDGE_STORE))),
        (cloud.name, lambda: cloud.put({**beat(APP_SERVICES_STORE), "_exp": APP_SERVICES_EXPIRY})),
        ("clock straight to Capella", lambda: clock.upsert("heartbeat::clock", beat("clock"))),
    ]
    down: dict[str, str] = {}
    last_kick = 0.0
    print(f"Heartbeats every {args.interval:g} s: " + ", ".join(n for n, _ in writers), flush=True)
    while True:
        started = time.monotonic()
        for name, write in writers:
            try:
                write()
                if name in down:
                    print(f"{time.strftime('%H:%M:%S')}  UP    {name} (was failing: {down.pop(name)})", flush=True)
            except Exception as ex:  # noqa: BLE001 - any failure means "this path is down"; keep beating the others
                reason = f"{type(ex).__name__}: {ex}"[:160]
                if name not in down:
                    print(f"{time.strftime('%H:%M:%S')}  DOWN  {name}: {reason}", flush=True)
                down[name] = reason
        if cloud.name not in down and time.monotonic() - last_kick > 15:
            # The App Endpoint answers: if Edge Server is still sitting out a retry wait, reconnect it now.
            try:
                if edge_wan.restart_if_retrying():
                    last_kick = time.monotonic()
                    print(f"{time.strftime('%H:%M:%S')}  KICK  App Endpoint is back: restarted Edge Server's replication "
                          "instead of waiting for its next retry", flush=True)
            except (Exception, SystemExit) as ex:  # noqa: BLE001 - edge_wan exits if Edge Server isn't answering
                last_kick = time.monotonic()
                print(f"{time.strftime('%H:%M:%S')}  WARN  couldn't restart Edge Server's replication: {ex}"[:200], flush=True)
        time.sleep(max(0.0, args.interval - (time.monotonic() - started)))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
