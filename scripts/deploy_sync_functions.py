#!/usr/bin/env python3
"""
Deploys sync-gateway/sync-functions.js to the `pos` App Endpoint - one
Access Control function per collection - via the Capella Management API,
replacing the manual "paste into each collection and click Save" step
(sync-gateway/app-services-setup.md §2 step 7).

Why the Management API and not the App Services Admin API (port 4985):
Capella's load balancer blocks `/{keyspace}/_config/sync` on 4985 (empty
awselb 403), so the only scriptable route is the control plane at
https://cloudapi.cloud.couchbase.com, authenticated with a Capella API key.

Optional in .env (enables the automatic upload):
    CAPELLA_API_KEY      Organization > API Keys > Generate Key. Give it
                         Project Owner (or Project Manager) on the project
                         holding the cluster, and add your IP to the key's
                         allowed list.
Optional (auto-discovered when blank, printed so you can pin them):
    CAPELLA_ORG_ID, CAPELLA_PROJECT_ID, CAPELLA_CLUSTER_ID, CAPELLA_APP_SERVICE_ID

Only functions that differ from what's deployed are uploaded. Changing a
function only affects documents mutated afterwards - `make sync` re-runs
seed_data.py right after this for that reason.

Without CAPELLA_API_KEY it falls back to a manual walkthrough: each
function is copied to the clipboard in turn for pasting into the Capella UI.

Usage:
    python scripts/deploy_sync_functions.py [--dry-run] [--manual] [--if-key]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import ENV_FILE

ROOT = Path(__file__).resolve().parent.parent
FUNCTIONS_FILE = ROOT / "sync-gateway" / "sync-functions.js"
API = "https://cloudapi.cloud.couchbase.com"
ENDPOINT = "pos"
SCOPE = "pos"
COLLECTIONS = ["stores", "menu_items", "modifiers", "employees", "customers",
               "orders", "order_status_events", "stock_levels"]


class ApiError(Exception):
    def __init__(self, status: int, url: str, body: str):
        super().__init__(f"{status} {url}\n    {body[:400]}")
        self.status = status


def env() -> dict[str, str]:
    return {k: v.strip() for k, v in re.findall(r"^([A-Z0-9_]+)=(.*)$", ENV_FILE.read_text(), re.M)}


def api(method: str, path: str, key: str, body: str | None = None, content_type: str = "application/json"):
    url = API + path
    req = urllib.request.Request(url, method=method, data=body.encode() if body is not None else None)
    req.add_header("Authorization", f"Bearer {key}")
    if body is not None:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode()
            return resp.status, raw
    except urllib.error.HTTPError as e:
        raise ApiError(e.code, url, e.read().decode(errors="replace")) from None


def api_json(path: str, key: str) -> dict:
    return json.loads(api("GET", path, key)[1] or "{}")


def pick(items: list[dict], what: str, pinned_hint: str) -> dict:
    if len(items) == 1:
        return items[0]
    names = ", ".join(f"{i.get('name')} ({i.get('id')})" for i in items) or "none"
    raise SystemExit(f"Can't pick a single {what} automatically - found: {names}.\n"
                     f"Set {pinned_hint} in .env.")


def discover(e: dict[str, str], key: str) -> tuple[str, str, str, str]:
    org = e.get("CAPELLA_ORG_ID") or pick(api_json("/v4/organizations", key).get("data", []),
                                          "organization", "CAPELLA_ORG_ID")["id"]
    project, cluster = e.get("CAPELLA_PROJECT_ID"), e.get("CAPELLA_CLUSTER_ID")
    cb_host = urlparse(e.get("CB_CONN_STRING", "")).hostname or ""

    if not (project and cluster):
        projects = [project] if project else [p["id"] for p in api_json(f"/v4/organizations/{org}/projects", key).get("data", [])]
        matches = []
        for pid in projects:
            for c in api_json(f"/v4/organizations/{org}/projects/{pid}/clusters", key).get("data", []):
                if cb_host and cb_host in (c.get("connectionString") or ""):
                    matches.append((pid, c["id"]))
        if len(matches) != 1:
            raise SystemExit(f"Couldn't match exactly one cluster to CB_CONN_STRING host {cb_host!r} "
                             f"(found {len(matches)}). Set CAPELLA_PROJECT_ID and CAPELLA_CLUSTER_ID in .env.")
        project, cluster = matches[0]

    app = e.get("CAPELLA_APP_SERVICE_ID")
    if not app:
        services = api_json(f"/v4/organizations/{org}/appservices", key).get("data", [])
        app = pick([s for s in services if s.get("clusterId") == cluster],
                   "App Service on this cluster", "CAPELLA_APP_SERVICE_ID")["id"]
    return org, project, cluster, app


def _matching_brace(text: str, open_at: int) -> int:
    """Index of the `}` closing the `{` at open_at, skipping strings and comments."""
    depth, i, n = 0, open_at, len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'`":
            i += 1
            while i < n and text[i] != ch:
                i += 2 if text[i] == "\\" else 1
        elif text.startswith("//", i):
            i = text.find("\n", i)
            i = n if i < 0 else i
        elif text.startswith("/*", i):
            i = text.find("*/", i + 2)
            i = n if i < 0 else i + 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise SystemExit(f"{FUNCTIONS_FILE.name}: unbalanced braces after offset {open_at}")


def load_functions() -> dict[str, str]:
    """Extract {collection: 'function (doc, oldDoc) {...}'} from sync-functions.js.

    Each function follows a `* pos.<collection>` comment header and is a bare
    `function (doc, oldDoc) {...}` - exactly what Capella's box expects, so
    it's taken verbatim (first `function` after the header to its matching
    closing brace)."""
    text = FUNCTIONS_FILE.read_text()
    funcs = {}
    for h in re.finditer(rf"^ \* {SCOPE}\.(\w+)\s*$", text, re.M):
        start = text.find("function", h.end())
        brace = text.find("{", start)
        if start < 0 or brace < 0:
            continue
        funcs[h.group(1)] = text[start:_matching_brace(text, brace) + 1].strip()
    missing = set(COLLECTIONS) - funcs.keys()
    if missing:
        raise SystemExit(f"{FUNCTIONS_FILE.name} has no function for: {sorted(missing)}")
    return funcs


def normalise(js: str) -> str:
    return re.sub(r"\s+", " ", js).strip()


def manual(funcs: dict[str, str]) -> int:
    """No API key: walk through the Capella UI, one collection at a time,
    with each function already on the clipboard (macOS pbcopy)."""
    import shutil
    import subprocess

    has_clip = bool(shutil.which("pbcopy"))
    print("No CAPELLA_API_KEY - manual mode. For each collection below:\n"
          f"  Capella > App Services > your App Service > App Endpoint '{ENDPOINT}'\n"
          "  > (collection) > Access Control and Data Validation\n"
          "  > select all, paste, click Save.\n"
          "(The App Services Admin API can't do this - Capella's load balancer\n"
          " blocks /_config/sync on port 4985.)\n")
    if not sys.stdin.isatty():
        print("Not a terminal - printing functions instead of prompting.\n")
    for i, coll in enumerate(COLLECTIONS, 1):
        if has_clip:
            subprocess.run(["pbcopy"], input=funcs[coll].encode(), check=True)
        print(f"[{i}/{len(COLLECTIONS)}] {coll}" + ("  - copied to clipboard" if has_clip else ""))
        if not has_clip or not sys.stdin.isatty():
            print(funcs[coll] + "\n")
        if sys.stdin.isatty():
            input("      paste into Capella, Save, then press Enter for the next one... ")
    print("\nAll 8 done. Run Resync on the App Endpoint in Capella so existing documents get the new\n"
          "channels, then `make sync` to verify and restart Edge Server.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="show what would change, upload nothing")
    parser.add_argument("--if-key", action="store_true", help="upload only if CAPELLA_API_KEY is set; otherwise skip quietly")
    parser.add_argument("--manual", action="store_true", help="clipboard walkthrough for the Capella UI, even with an API key")
    args = parser.parse_args()

    e = env()
    funcs = load_functions()
    key = e.get("CAPELLA_API_KEY")
    if args.if_key and not key:
        print("No CAPELLA_API_KEY - skipping upload (assuming the functions were pasted via `make sync-deploy`).")
        return 0
    if args.manual or not key:
        return 0 if args.dry_run else manual(funcs)
    try:
        org, project, cluster, app = discover(e, key)
    except ApiError as err:
        print(f"Capella API discovery failed: {err}")
        if err.status in (401, 403):
            print("  -> check CAPELLA_API_KEY is valid, has a role on this project, and allows your IP.")
        return 1
    print(f"org={org}\nproject={project}\ncluster={cluster}\napp_service={app}\n")

    base = (f"/v4/organizations/{org}/projects/{project}/clusters/{cluster}"
            f"/appservices/{app}/appEndpoints")
    failed = 0
    for coll in COLLECTIONS:
        keyspace = f"{ENDPOINT}.{SCOPE}.{coll}"
        path = f"{base}/{keyspace}/accessControlFunction"
        try:
            _, current = api("GET", path, key)
        except ApiError as err:
            current = "" if err.status == 404 else None
            if current is None:
                print(f"  FAIL  {coll:20} reading current function: {err}")
                failed += 1
                continue
        # GET may return raw JS or a JSON wrapper - compare on the JS either way.
        try:
            parsed = json.loads(current)
            if isinstance(parsed, dict):
                current = parsed.get("accessControlFunction") or parsed.get("function") or current
        except (ValueError, TypeError):
            pass

        if normalise(current) == normalise(funcs[coll]):
            print(f"  ok    {coll:20} already up to date")
            continue
        if args.dry_run:
            print(f"  would {coll:20} upload ({'replace default' if not current.strip() else 'update'})")
            continue
        try:
            status, _ = api("PUT", path, key, funcs[coll], content_type="application/javascript")
            print(f"  done  {coll:20} {status}")
        except ApiError as err:
            print(f"  FAIL  {coll:20} {err}")
            failed += 1

    if failed:
        print(f"\n{failed} collection(s) failed.")
        return 1
    print("\nDry run - nothing uploaded." if args.dry_run else
          "\nDeployed. Re-seed so existing documents get re-channelled (make sync does this).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
