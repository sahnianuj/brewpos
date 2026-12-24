#!/usr/bin/env python3
"""
Simulates the store losing (and regaining) its internet link, for the
offline-resilience step of the demo. Only Edge Server's upstream
replication to Capella stops - the browser tabs keep talking to Edge Server
over the LAN, so the whole store keeps working.

  offline  stop the replication (DELETE /_replicate/{task_id})
  online   start it again from config.json's `replications` entry
           (POST /_replicate); writes made while offline flush to Capella
  status   show the replication task, if any

Uses Edge Server's local `admin` user (EDGE_SERVER_ADMIN_PASSWORD in .env).
Run via `make offline` / `make online`.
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
CONFIG = ROOT / "edge-server" / "etc" / "config.json"


def call(method: str, path: str, body: dict | None = None) -> tuple[int, str]:
    m = re.search(r"^EDGE_SERVER_ADMIN_PASSWORD=(.*)$", (ROOT / ".env").read_text(), re.M)
    if not m or not m.group(1).strip():
        sys.exit("EDGE_SERVER_ADMIN_PASSWORD is blank in .env - run `make edge-config` first.")
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Authorization", "Basic " + base64.b64encode(f"admin:{m.group(1).strip()}".encode()).decode())
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except urllib.error.URLError as e:
        sys.exit(f"Edge Server isn't answering on {BASE} ({e.reason}) - start it with `make dev` or `make edge-up`.")


def tasks() -> list[dict]:
    status, body = call("GET", "/_replicate")
    return [t for t in json.loads(body) if t.get("type") == "replication"] if status == 200 and body else []


def show() -> None:
    ts = [t for t in tasks() if str(t.get("status", "")).lower() != "stopped"]
    if not ts:
        print("Capella replication: stopped - the store is OFFLINE (`make online` reconnects)")
    for t in ts:
        err = f" - {t['error']}" if t.get("error") else ""
        print(f"Capella replication: task {t['task_id']} {t.get('status')}, "
              f"{t.get('docs_transferred', 0)} docs transferred{err}")


def offline() -> int:
    ts = [t for t in tasks() if str(t.get("status", "")).lower() != "stopped"]
    if not ts:
        print("Already offline - no replication running.")
        return 0
    for t in ts:
        status, body = call("DELETE", f"/_replicate/{t['task_id']}")
        if status >= 300:
            print(f"Could not stop task {t['task_id']}: HTTP {status} {body}")
            return 1
    print("Store is OFFLINE: Edge Server stopped syncing with Capella.\n"
          "Keep using Register / Label / KDS / Pickup - it all still works over the LAN.\n"
          "Run `make online` to reconnect.")
    return 0


def restart_if_retrying() -> bool:
    """Reconnect NOW if the replication is offline and waiting to retry. After a failed connection Edge Server waits
    2, 4, 8 ... s before each retry, up to 5 minutes, and its config has no setting for that. So after an App Endpoint
    pause it can sit out minutes of a link that's already back. Stopping the task and starting it again from
    config.json connects at once. A replication stopped on purpose (`make offline`) isn't "offline", so it's left
    alone. Returns True if it restarted one."""
    waiting = [t for t in tasks() if str(t.get("status", "")).lower() == "offline"]
    if not waiting:
        return False
    for t in waiting:
        call("DELETE", f"/_replicate/{t['task_id']}")
    status, body = call("POST", "/_replicate", json.loads(CONFIG.read_text())["replications"][0])
    if status >= 300:
        raise RuntimeError(f"could not restart Edge Server's replication: HTTP {status} {body[:200]}")
    return True


def online() -> int:
    if restart_if_retrying():
        print("Edge Server was waiting to retry the link: restarted its replication, so it reconnects now...")
    elif any(str(t.get("status", "")).lower() != "stopped" for t in tasks()):
        print("Already online.")
        show()
        return 0
    else:
        repl = json.loads(CONFIG.read_text())["replications"][0]
        status, body = call("POST", "/_replicate", repl)
        if status >= 300:
            print(f"Could not restart replication: HTTP {status} {body}\n"
                  "Fallback: `docker restart brewpos-edge-server` restarts it from config.json.")
            return 1
    print("Store is ONLINE again - writes made while offline are flushing to Capella...")
    for _ in range(15):
        time.sleep(1)
        ts = tasks()
        if ts and str(ts[0].get("status", "")).lower() == "idle":
            break
    show()
    return 0


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "offline":
        return offline()
    if cmd == "online":
        return online()
    if cmd == "status":
        show()
        return 0
    sys.exit(f"usage: {Path(__file__).name} offline|online|status")


if __name__ == "__main__":
    sys.exit(main())
