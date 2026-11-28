#!/usr/bin/env python3
"""
Waits for the local Edge Server to answer, then reports whether its
upstream replication to Capella is healthy and how many documents each
local collection holds. Used by `make dev` before starting the web app.

Exits 1 only if Edge Server never responds. Replication problems or empty
collections are printed as warnings, since the web app still starts.
"""
from __future__ import annotations

import base64
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "http://localhost:59840"
TIMEOUT_S = 30
COLLECTIONS = ["stores", "menu_items", "modifiers", "employees", "customers",
               "orders", "order_status_events", "stock_levels"]


def admin_password() -> str:
    m = re.search(r"^EDGE_SERVER_ADMIN_PASSWORD=(.*)$", (ROOT / ".env").read_text(), re.M)
    return m.group(1).strip() if m else ""


def get(path: str, password: str) -> tuple[int, str]:
    req = urllib.request.Request(BASE + path)
    if password:
        req.add_header("Authorization", "Basic " + base64.b64encode(f"admin:{password}".encode()).decode())
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, ""


def main() -> int:
    print(f"Waiting for Edge Server on {BASE}", end="", flush=True)
    for _ in range(TIMEOUT_S):
        try:
            get("/", "")
            print(" - up")
            break
        except (urllib.error.URLError, ConnectionError, OSError):
            print(".", end="", flush=True)
            time.sleep(1)
    else:
        print(" - not responding. Check: make edge-logs")
        return 1

    password = admin_password()
    if not password:
        print("  (no EDGE_SERVER_ADMIN_PASSWORD in .env - skipping replication/doc checks)")
        return 0

    status, body = get("/_active_tasks", password)
    # Only the upstream replication - open browser tabs add "changes" (SSE) tasks too.
    tasks = [t for t in (json.loads(body) if status == 200 and body else []) if t.get("type") == "replication"]
    for t in tasks:
        state = t.get("status", "?")
        err = t.get("error")
        print(f"  Capella replication: {state}" + (f" - {err}" if err else ""))
        if err or state.lower() == "stopped":
            print("    -> check `make test` and `make edge-logs`")
    if not tasks:
        print("  Capella replication: no task running - check `make edge-logs`")

    counts = {}
    for c in COLLECTIONS:
        status, body = get(f"/store.pos.{c}/_all_docs", password)
        counts[c] = len(json.loads(body).get("rows", [])) if status == 200 and body else None
    print("  Local docs: " + ", ".join(f"{c}={n if n is not None else '?'}" for c, n in counts.items()))
    if all(not n for n in counts.values()):
        print("  WARNING: Edge Server has no data yet - the screens will be empty. Existing Capella\n"
              "  documents need a Resync on the `pos` App Endpoint so they land in Edge Server's\n"
              "  channels, then `make sync`.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
