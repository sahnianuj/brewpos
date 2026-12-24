#!/usr/bin/env python3
"""
Start Act 2's background processes, print OK for each and return (`make hq-destroy` stops all three):

  1. the HQ bridge (hq/bridge.py) on :8600: OK once it is consuming its topics. Log: hq/bridge.log (`make hq-logs`).
  2. store 20873's order simulator (scripts/simulate_traffic.py --via-app-services, an order every 5 s through the
     App Endpoint's REST API, so pausing the App Endpoint stops its sales too): the steady traffic the demo needs.
     Log: hq/traffic.log.
  3. the sync heartbeats (scripts/store_heartbeat.py): heartbeat docs through each store's sync path every 5 s, plus
     the clock tick straight to Capella. Head Office's LIVE / QUIET comes from these (story 5). Log: hq/heartbeat.log.

Anything already running is left as is and reported. Run with the project's virtualenv Python (`make hq` does).
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8600
LOG = ROOT / "hq" / "bridge.log"
TRAFFIC_LOG = ROOT / "hq" / "traffic.log"
TRAFFIC_STORE = "20873"
TRAFFIC_ARGS = ["scripts/simulate_traffic.py", "--store", TRAFFIC_STORE, "--interval", "5", "--via-app-services"]
HEALTH = f"http://127.0.0.1:{PORT}/hq/health"
HEARTBEAT_LOG = ROOT / "hq" / "heartbeat.log"
HEARTBEAT = "scripts/store_heartbeat.py"
TIMEOUT = 60  # seconds for the Kafka consumer to join and get its partitions


def listener() -> int | None:
    out = subprocess.run(["lsof", "-t", f"-iTCP:{PORT}", "-sTCP:LISTEN"], capture_output=True, text=True).stdout.split()
    return int(out[0]) if out else None


def health() -> dict | None:
    try:
        with urllib.request.urlopen(HEALTH, timeout=3) as r:
            return json.load(r)
    except (urllib.error.URLError, ConnectionError, TimeoutError, json.JSONDecodeError):
        return None


def ready(h: dict | None) -> bool:
    return bool(h and h.get("ok") and h.get("topics_assigned") and all(h["topics_assigned"].values()))


def report(h: dict, pid: int) -> None:
    topics = ", ".join(h.get("topics_assigned", {}))
    print(f"OK    HQ bridge running on http://localhost:{PORT} (pid {pid}), consuming {topics}")
    print(f"      log: make hq-logs    stop: make hq-destroy")


def tail(n: int = 15) -> str:
    return "\n".join(LOG.read_text(errors="replace").splitlines()[-n:]) if LOG.exists() else "(no log)"


def traffic_pids() -> list[int]:
    """Running simulators for store 20873 (matched on the command line, so other stores' simulators don't count)."""
    out = subprocess.run(["pgrep", "-f", f"simulate_traffic.py --store {TRAFFIC_STORE}"], capture_output=True, text=True)
    return [int(p) for p in out.stdout.split()]


def start_traffic() -> int:
    running = traffic_pids()
    if running:
        print(f"OK    store {TRAFFIC_STORE} traffic already running (pid {running[0]}), an order every 5 s")
        return 0
    with TRAFFIC_LOG.open("w") as log:
        proc = subprocess.Popen([sys.executable, *TRAFFIC_ARGS], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)
    time.sleep(5)  # connecting to Capella takes a few seconds; a bad .env or network fails within them
    if proc.poll() is not None:
        lines = "\n".join(TRAFFIC_LOG.read_text(errors="replace").splitlines()[-15:])
        print(f"FAIL  store {TRAFFIC_STORE} traffic exited (code {proc.returncode}). Last lines of hq/traffic.log:\n{lines}")
        return 1
    print(f"OK    store {TRAFFIC_STORE} traffic running (pid {proc.pid}), an order every 5 s through the App Endpoint   log: hq/traffic.log")
    return 0


def start_heartbeat() -> int:
    out = subprocess.run(["pgrep", "-f", HEARTBEAT], capture_output=True, text=True).stdout.split()
    if out:
        print(f"OK    sync heartbeats already running (pid {out[0]})")
        return 0
    with HEARTBEAT_LOG.open("w") as log:
        proc = subprocess.Popen([sys.executable, HEARTBEAT], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)
    time.sleep(8)  # the Capella connection and the first beat on each path
    if proc.poll() is not None:
        lines = "\n".join(HEARTBEAT_LOG.read_text(errors="replace").splitlines()[-15:])
        print(f"FAIL  sync heartbeats exited (code {proc.returncode}). Last lines of hq/heartbeat.log:\n{lines}")
        return 1
    downs = [l for l in HEARTBEAT_LOG.read_text(errors="replace").splitlines() if " DOWN " in l]
    if downs:
        print(f"WARN  sync heartbeats running (pid {proc.pid}) but a path is failing:\n      " + "\n      ".join(downs))
    else:
        print(f"OK    sync heartbeats running (pid {proc.pid}), every 5 s   log: hq/heartbeat.log")
    return 0


def main() -> int:
    code = start_bridge()
    return code or start_traffic() or start_heartbeat()


def start_bridge() -> int:
    pid = listener()
    if pid:
        cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
        if "hq.bridge" not in cmd:
            print(f"FAIL  port {PORT} is used by something else (pid {pid}):\n      {cmd.strip()}")
            return 1
        h = health()
        if ready(h):
            print("Already running - after make confluent-deploy, run make hq-destroy first so it picks up the new keys.")
            report(h, pid)
            return 0
        print(f"FAIL  an HQ bridge is running (pid {pid}) but isn't healthy: {h}. Run make hq-destroy, then make hq.")
        return 1

    with LOG.open("w") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "hq.bridge:app", "--port", str(PORT)],
            cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True,
        )
    print(f"Starting the HQ bridge (pid {proc.pid}) ...")
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            print(f"FAIL  the HQ bridge exited (code {proc.returncode}). Last lines of {LOG.relative_to(ROOT)}:\n{tail()}")
            return 1
        h = health()
        if ready(h):
            report(h, proc.pid)
            return 0
        time.sleep(1)
    proc.terminate()
    print(f"FAIL  the HQ bridge didn't start consuming within {TIMEOUT} s, so it was stopped. "
          f"Last lines of {LOG.relative_to(ROOT)}:\n{tail()}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
