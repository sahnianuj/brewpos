#!/usr/bin/env python3
"""
Generates edge-server/etc/config.json and edge-server/etc/users.json - the
two gitignored files Edge Server needs before `docker compose up` works.

config.json
    Copied from config.example.json, with the replication target and
    upstream credential filled in from .env (APP_SERVICES_BASE_URL,
    EDGE_SERVER_UPSTREAM_USERNAME / EDGE_SERVER_UPSTREAM_PASSWORD).

users.json
    One local device credential per role (passwords match the README's
    "Device credentials" table) plus an `admin` user for the offline demo
    step (`/_replicate`). Hashes are produced by Edge Server's own
    `--add-user` CLI inside the Docker image, so they're always in the
    format the server expects; the per-collection `access` blocks are then
    added here (the CLI can't set them) - see
    docs/stories/edge-demo-release/04-define-local-device-rbac.md.

If EDGE_SERVER_UPSTREAM_USERNAME/PASSWORD or EDGE_SERVER_ADMIN_PASSWORD are
blank in .env, they're generated and written back to .env, so the same
values are used later by scripts/create_edge_server_upstream_user.py.

Existing files are left alone unless you pass --force.

Usage:
    python scripts/generate_edge_config.py [--force]
"""
from __future__ import annotations

import argparse
import json
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import ValidationError

from app.config import ENV_FILE, Settings

ROOT = Path(__file__).resolve().parent.parent
ETC = ROOT / "edge-server" / "etc"
EXAMPLE = ETC / "config.example.json"
CONFIG = ETC / "config.json"
USERS = ETC / "users.json"

IMAGE = "couchbase/edge-server:latest"
DB = "store"
SCOPE = "pos"
DEFAULT_UPSTREAM_USER = "store-10492-edge"

R, RW = ["read"], ["read", "write"]

# Local device roles - passwords from README.md "Device credentials",
# access from story 04's role table.
ROLES: dict[str, tuple[str, dict[str, list[str]]]] = {
    "register-1": ("Register2026!", {
        "stores": R, "menu_items": R, "modifiers": R, "employees": R, "customers": R,
        "orders": RW, "order_status_events": RW, "stock_levels": RW,
    }),
    "kds-1": ("Kds2026!", {"employees": R, "orders": RW, "order_status_events": RW}),
    "pickup-1": ("Pickup2026!", {"orders": RW, "order_status_events": RW}),
    "manager-1": ("Manager2026!", {
        "employees": R, "orders": R, "order_status_events": R, "stock_levels": R,
    }),
    "label-1": ("LabelStation2026!", {"orders": R, "order_status_events": RW}),
}


def strong_password() -> str:
    # Guarantees upper, lower, digit and symbol for Capella's password policy.
    return secrets.token_urlsafe(18).replace("-", "x").replace("_", "y") + "Aa9!"


def set_env_value(key: str, value: str) -> None:
    """Set KEY=value in .env, replacing a blank `KEY=` line or appending."""
    text = ENV_FILE.read_text()
    pattern = re.compile(rf"^{re.escape(key)}=.*$", re.M)
    if pattern.search(text):
        text = pattern.sub(f"{key}={value}", text, count=1)
    else:
        text = text.rstrip("\n") + f"\n{key}={value}\n"
    ENV_FILE.write_text(text)
    print(f"  .env: set {key}")


def env_value(key: str) -> str:
    m = re.search(rf"^{re.escape(key)}=(.*)$", ENV_FILE.read_text(), re.M)
    return m.group(1).strip() if m else ""


def build_config(settings: Settings) -> dict:
    host = urlparse(settings.app_services_base_url or "").hostname
    if not host:
        raise SystemExit("APP_SERVICES_BASE_URL in .env is blank or has no hostname "
                         "(expected wss://<app-id>.apps.cloud.couchbase.com:4984).")

    user = settings.edge_server_upstream_username
    password = settings.edge_server_upstream_password
    if not user:
        user = DEFAULT_UPSTREAM_USER
        set_env_value("EDGE_SERVER_UPSTREAM_USERNAME", user)
    if not password:
        password = strong_password()
        set_env_value("EDGE_SERVER_UPSTREAM_PASSWORD", password)

    config = json.loads(EXAMPLE.read_text())
    rep = config["replications"][0]
    rep["target"] = f"wss://{host}:4984/{SCOPE}"
    rep["auth"] = {"user": user, "password": password}
    return config


def hash_users(passwords: dict[str, str]) -> dict[str, dict]:
    """Run `couchbase-edge-server --add-user` in the image to get bcrypt hashes."""
    if not shutil.which("docker"):
        raise SystemExit("docker not found - install Docker Desktop, then run `make edge-pull`.")
    with tempfile.TemporaryDirectory() as tmp:
        for i, (name, password) in enumerate(passwords.items()):
            cmd = ["docker", "run", "--rm", "-v", f"{tmp}:/work", "--entrypoint", "couchbase-edge-server",
                   IMAGE, "--add-user", "/work/users.json", name, "--password", password]
            if i == 0:
                cmd.insert(cmd.index("--add-user") + 1, "--create")
            if name == "admin":
                cmd += ["--role", "admin"]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode != 0:
                raise SystemExit(f"--add-user failed for '{name}':\n{res.stderr or res.stdout}")
        raw = (Path(tmp) / "users.json").read_text()
    # The CLI writes a leading `// comment` line (JSON5); strip it for json.loads.
    return json.loads("\n".join(l for l in raw.splitlines() if not l.lstrip().startswith("//")))


def build_users() -> dict:
    admin_password = env_value("EDGE_SERVER_ADMIN_PASSWORD")
    if not admin_password:
        admin_password = strong_password()
        set_env_value("EDGE_SERVER_ADMIN_PASSWORD", admin_password)

    passwords = {"admin": admin_password, **{name: pw for name, (pw, _) in ROLES.items()}}
    users = hash_users(passwords)
    for name, (_, access) in ROLES.items():
        users[name].pop("roles", None)
        users[name]["access"] = {f"{DB}.{SCOPE}.{coll}": perms for coll, perms in access.items()}
    return users


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="overwrite existing config.json / users.json")
    args = parser.parse_args()

    try:
        settings = Settings()
    except ValidationError as e:
        print(f"Missing/invalid .env: {e}")
        return 1

    for path, builder in ((CONFIG, lambda: build_config(settings)), (USERS, build_users)):
        rel = path.relative_to(ROOT)
        if path.exists() and not args.force:
            print(f"  skip  {rel} (exists - use --force / `make edge-config FORCE=1` to regenerate)")
            continue
        data = builder()
        path.write_text(json.dumps(data, indent=2) + "\n")
        path.chmod(0o600)
        print(f"  wrote {rel}")

    print("\nNext: create Edge Server's App User on Capella with the EDGE_SERVER_UPSTREAM_* values")
    print("now in .env (scripts/create_edge_server_upstream_user.py, or manually - see")
    print("sync-gateway/app-services-setup.md §3), then `make edge-up`.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
