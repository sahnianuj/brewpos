#!/usr/bin/env python3
"""
Stop what `make hq` started: the HQ bridge on :8600, store 20873's order simulator and the sync heartbeats. Run it after
`make confluent-deploy` (the bridge reads .env only at startup, so an old one keeps pointing at the old cluster),
before `make confluent-destroy`, or when the demo is over. Then `make hq` starts both again.

Stops a process only if it is the HQ bridge (`hq.bridge` in its command line) or the 20873 simulator
(`simulate_traffic.py --store 20873`) or the heartbeat writer (`store_heartbeat.py`); anything else on :8600, and other stores' simulators, are left alone.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

PORT = 8600


def listeners() -> list[int]:
    out = subprocess.run(["lsof", "-t", f"-iTCP:{PORT}", "-sTCP:LISTEN"], capture_output=True, text=True)
    return [int(p) for p in out.stdout.split()]


def command(pid: int) -> str:
    return subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


TRAFFIC = "simulate_traffic.py --store 20873"


def stop_traffic() -> None:
    out = subprocess.run(["pgrep", "-f", TRAFFIC], capture_output=True, text=True)
    pids = [int(p) for p in out.stdout.split()]
    if not pids:
        print("No store 20873 traffic running.")
    for pid in pids:
        os.kill(pid, signal.SIGTERM)
        print(f"Stopped store 20873 traffic (pid {pid}).")


def stop_heartbeat() -> None:
    out = subprocess.run(["pgrep", "-f", "scripts/store_heartbeat.py"], capture_output=True, text=True)
    pids = [int(p) for p in out.stdout.split()]
    if not pids:
        print("No sync heartbeats running.")
    for pid in pids:
        os.kill(pid, signal.SIGTERM)
        print(f"Stopped the sync heartbeats (pid {pid}).")


def main() -> int:
    code = stop_bridge()
    stop_traffic()
    stop_heartbeat()
    return code


def stop_bridge() -> int:
    pids = listeners()
    if not pids:
        print(f"No HQ bridge running on :{PORT}.")
        return 0
    for pid in pids:
        cmd = command(pid)
        if "hq.bridge" not in cmd:
            print(f"Port {PORT} is used by something else (pid {pid}), not the HQ bridge - left alone:\n  {cmd}")
            return 1
        os.kill(pid, signal.SIGTERM)
        for _ in range(20):  # up to 5 s for it to shut down cleanly
            if pid not in listeners():
                break
            time.sleep(0.25)
        else:
            os.kill(pid, signal.SIGKILL)
        print(f"Stopped the HQ bridge (pid {pid}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
