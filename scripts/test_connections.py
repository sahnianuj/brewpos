#!/usr/bin/env python3
"""
Checks every connection configured in .env and reports which ones work.

Checks, in order:
  1. Capella cluster (CB_CONN_STRING / CB_USERNAME / CB_PASSWORD) - SDK
     connect, then that bucket CB_BUCKET exists and has the `pos` scope.
  2. App Services public endpoint as APP_SERVICES_USERNAME (port 4984).
  3. App Services Admin API as APP_SERVICES_ADMIN_* (port 4985), falling
     back to APP_SERVICES_USERNAME/PASSWORD when blank - same as
     scripts/assign_app_service_channels.py.
  4. App Services public endpoint as EDGE_SERVER_UPSTREAM_USERNAME.

Optional credentials left blank are reported as SKIP, not FAIL. Exits 1
if any check fails, so it works in CI / `make test`.

Usage:
    python scripts/test_connections.py
"""
from __future__ import annotations

import base64
import contextlib
import io
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import ValidationError

from app.config import ENV_FILE, Settings

ENDPOINT = "pos"  # the single App Endpoint / scope - see README "Data model"
HTTP_TIMEOUT = 15

OK, FAIL, SKIP, WARN = "OK", "FAIL", "SKIP", "WARN"
_COLOURS = {OK: "\033[32m", FAIL: "\033[31m", SKIP: "\033[90m", WARN: "\033[33m"}
_RESET = "\033[0m"

results: list[tuple[str, str, str]] = []


def report(name: str, status: str, detail: str) -> None:
    results.append((name, status, detail))
    colour = _COLOURS[status] if sys.stdout.isatty() else ""
    reset = _RESET if colour else ""
    print(f"  {colour}{status:<4}{reset}  {name:<34} {detail}")


# --- Capella cluster -------------------------------------------------------

def check_cluster(settings: Settings) -> None:
    name = "Capella cluster (CB_*)"
    try:
        from app import db  # imports the couchbase SDK
    except ImportError as e:
        report(name, FAIL, f"couchbase SDK not installed ({e}) - run `make install`")
        return

    log = io.StringIO()
    try:
        with contextlib.redirect_stdout(log):
            cluster = db.connect()
    except Exception as e:  # noqa: BLE001 - any failure is a FAIL here
        report(name, FAIL, f"{type(e).__name__}: {_first_line(e)}")
        print("        -> check CB_CONN_STRING (couchbases://...), CB_USERNAME/CB_PASSWORD,")
        print("           and that your IP is in the cluster's Allowed IP Addresses.")
        return
    report(name, OK, f"connected to {settings.cb_conn_string} as '{settings.cb_username}'")

    bname = f"Bucket '{settings.cb_bucket}'"
    try:
        scopes = [s.name for s in cluster.bucket(settings.cb_bucket).collections().get_all_scopes()]
    except Exception as e:  # noqa: BLE001
        report(bname, FAIL, f"{type(e).__name__}: {_first_line(e)}")
        print("        -> create the bucket in the Capella UI, and give CB_USERNAME access to it.")
        return
    if ENDPOINT in scopes:
        report(bname, OK, f"found, scope '{ENDPOINT}' present")
    else:
        report(bname, WARN, f"found, but no '{ENDPOINT}' scope yet - run `make setup`")


# --- App Services ----------------------------------------------------------

def _host(settings: Settings) -> str | None:
    return urlparse(settings.app_services_base_url or "").hostname


def check_http(name: str, url: str, username: str | None, password: str | None, hint_401: str) -> None:
    req = urllib.request.Request(url, method="GET")
    if username and password:
        token = base64.b64encode(f"{username}:{password}".encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
    who = f"as '{username}'" if username else "(no credential)"
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            report(name, OK, f"{resp.status} {url} {who}")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace").strip()
        server = e.headers.get("Server", "")
        if e.code == 403 and (not body or "awselb" in server.lower() or "<html" in body.lower()):
            # Rejected by Capella's load balancer before the credential was ever checked.
            report(name, FAIL, f"403 from load balancer ({server or 'no Server header'}, empty body) at {url} {who}")
            print("        -> most likely your IP isn't in this App Service's Settings > Allowed IP Addresses")
            print("           list (separate from the cluster's). The username/password weren't checked.")
        elif e.code == 401:
            report(name, FAIL, f"401 unauthorized at {url} {who} - {hint_401}")
        elif e.code == 403:
            report(name, FAIL, f"403 forbidden at {url} {who} - {hint_401}")
            print(f"        server said: {body[:200]}")
        elif e.code == 404:
            report(name, FAIL, f"404 at {url} - App Endpoint '{ENDPOINT}' not found (name must be exactly '{ENDPOINT}')")
        else:
            report(name, FAIL, f"{e.code} at {url} {who}: {body[:120]}")
    except urllib.error.URLError as e:
        report(name, FAIL, f"unreachable {url} {who}: {e.reason} - check the hostname and the App Service's Allowed IP list")
    except Exception as e:  # noqa: BLE001 - e.g. socket timeout
        report(name, FAIL, f"{type(e).__name__} at {url}: {_first_line(e)}")


def check_app_services(settings: Settings) -> None:
    host = _host(settings)
    if not settings.app_services_base_url:
        for n in ("App Services (APP_SERVICES_*)", "App Services Admin API", "Edge Server upstream user"):
            report(n, SKIP, "APP_SERVICES_BASE_URL is blank")
        return
    if not host:
        report("App Services (APP_SERVICES_*)", FAIL,
               f"can't parse a hostname from APP_SERVICES_BASE_URL={settings.app_services_base_url!r}")
        return

    public_url = f"https://{host}:4984/{ENDPOINT}/"
    # Probe /_user/, not the db root: Capella's load balancer only exposes
    # some Admin API paths - /pos/ and /pos/_config return an empty awselb
    # 403 even when /pos/_user/ (what our scripts actually call) works.
    admin_url = f"https://{host}:4985/{ENDPOINT}/_user/"

    # 1. Sync / browser App User
    if settings.app_services_username and settings.app_services_password:
        check_http("App Services (APP_SERVICES_*)", public_url,
                   settings.app_services_username, settings.app_services_password,
                   "wrong APP_SERVICES_USERNAME/PASSWORD, or the App User doesn't exist")
    else:
        report("App Services (APP_SERVICES_*)", SKIP, "APP_SERVICES_USERNAME/PASSWORD blank")

    # 2. Admin API (falls back to the sync credential, like assign_app_service_channels.py)
    admin_name = "App Services Admin API"
    if settings.effective_admin_username and settings.effective_admin_password:
        if not settings.app_services_admin_username:
            admin_name += " (fallback creds)"
        check_http(admin_name, admin_url,
                   settings.effective_admin_username, settings.effective_admin_password,
                   "an App User can't call the Admin API; it needs an App Services admin credential "
                   "(see Capella docs: 'Grant Admin Access to REST APIs')")
    else:
        report(admin_name, SKIP, "no admin or APP_SERVICES_* credential set")

    # 3. Edge Server's own upstream App User
    if settings.edge_server_upstream_username and settings.edge_server_upstream_password:
        check_http("Edge Server upstream user", public_url,
                   settings.edge_server_upstream_username, settings.edge_server_upstream_password,
                   "wrong EDGE_SERVER_UPSTREAM_* - rerun scripts/create_edge_server_upstream_user.py")
    else:
        report("Edge Server upstream user", SKIP, "EDGE_SERVER_UPSTREAM_USERNAME/PASSWORD blank")


# --- main ------------------------------------------------------------------

def _first_line(e: Exception) -> str:
    text = str(e).strip().splitlines()
    return text[0][:160] if text else ""


def main() -> int:
    print(f"Testing connections from {ENV_FILE}\n")
    if not ENV_FILE.exists():
        print(f"  {FAIL}  .env not found - run: cp .env.example .env")
        return 1
    try:
        settings = Settings()
    except ValidationError as e:
        missing = ", ".join(str(err["loc"][0]).upper() for err in e.errors())
        print(f"  {FAIL}  .env is missing required values: {missing}")
        return 1

    check_cluster(settings)
    check_app_services(settings)

    failed = [n for n, s, _ in results if s == FAIL]
    counts = {s: sum(1 for _, st, _ in results if st == s) for s in (OK, WARN, SKIP, FAIL)}
    print(f"\n{counts[OK]} ok, {counts[WARN]} warning, {counts[SKIP]} skipped, {counts[FAIL]} failed")
    if failed:
        print("Not working: " + ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
