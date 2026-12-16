#!/usr/bin/env python3
"""
Story 2: give Confluent's managed Couchbase source connector access to Capella.

    make capella-connector-access

1. Adds Confluent's connector egress IPs for AWS us-east-2 (the `connect_egress_cidrs` Terraform output, so run
   `make confluent-up` first) to the Capella cluster's Allowed IP Addresses, comment "confluent-connect".
2. Creates the database user CB_CONNECTOR_USERNAME (default kafka-connector) with Read on brew.pos.orders only, and
   writes its generated password into .env as CB_CONNECTOR_PASSWORD.

Both steps are idempotent: addresses and the user that already exist are left alone.

With CAPELLA_API_KEY in .env (Capella > Organization > API Keys, a role on the project that can manage cluster access,
and your current IP allowed on the key) it does this through the Capella Management API v4, reusing the discovery in
deploy_sync_functions.py. Without it, it prints the same steps for the Capella UI. Never prints a secret.
"""
from __future__ import annotations

import json
import secrets
import string
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from confluent import write_env  # noqa: E402
from deploy_sync_functions import ApiError, api, api_json, discover, env  # noqa: E402

TF_DIR = ROOT / "infra" / "confluent"
BUCKET, SCOPE, COLLECTION = "brew", "pos", "orders"
COMMENT = "confluent-connect"


def egress_cidrs() -> list[str]:
    result = subprocess.run(
        ["terraform", f"-chdir={TF_DIR}", "output", "-json", "connect_egress_cidrs"], capture_output=True, text=True
    )
    if result.returncode != 0 or not result.stdout.strip():
        sys.exit("No connect_egress_cidrs Terraform output yet - run: make confluent-up")
    return json.loads(result.stdout)


def new_password() -> str:
    """Capella wants 8+ characters with upper, lower, digit and a special character. Capella rejects '=' (seen
    2026-12-15) and Confluent rejects backslash, so only a few plain specials are used."""
    specials = "#@_"
    alphabet = string.ascii_letters + string.digits + specials
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(24))
        if (any(c.islower() for c in pw) and any(c.isupper() for c in pw)
                and any(c.isdigit() for c in pw) and any(c in specials for c in pw)):
            return pw


def manual(cidrs: list[str], username: str) -> int:
    print("No CAPELLA_API_KEY in .env - do these two steps in the Capella UI (or add a key and rerun):\n")
    print(f"  1. Cluster > Settings > Cluster Access > Create Cluster Access: name {username},")
    print(f"     Read on bucket {BUCKET} > scope {SCOPE} > collection {COLLECTION} only.")
    print("     Put the password in .env as CB_CONNECTOR_PASSWORD.")
    print(f"  2. Cluster > Settings > Allowed IP Addresses > Add Allowed IP, comment {COMMENT}, for each of:")
    for c in cidrs:
        print(f"       {c}")
    print("\nThen: make confluent-up   (creates the connector)")
    return 0


def main() -> int:
    e = env()
    cidrs = egress_cidrs()
    username = e.get("CB_CONNECTOR_USERNAME") or "kafka-connector"
    key = e.get("CAPELLA_API_KEY")
    if not key:
        return manual(cidrs, username)

    try:
        org, project, cluster, _ = discover(e, key)
    except ApiError as err:
        sys.exit(f"Capella API refused discovery: {err}\n  -> check CAPELLA_API_KEY, its project role, and its allowed IPs.")
    base = f"/v4/organizations/{org}/projects/{project}/clusters/{cluster}"

    # 1. Allowed IP addresses
    existing = {a.get("cidr") for a in api_json(f"{base}/allowedcidrs?perPage=100", key).get("data", [])}
    added = 0
    for cidr in cidrs:
        if cidr in existing:
            continue
        api("POST", f"{base}/allowedcidrs", key, json.dumps({"cidr": cidr, "comment": COMMENT}))
        added += 1
    print(f"Allowed IPs: added {added}, already present {len(cidrs) - added} (of {len(cidrs)} Confluent egress addresses)")

    # 2. Database user, read-only on brew.pos.orders
    users = {u.get("name") for u in api_json(f"{base}/users?perPage=100", key).get("data", [])}
    if username in users:
        if e.get("CB_CONNECTOR_PASSWORD"):
            print(f"Database user {username}: already exists, password already in .env")
        else:
            sys.exit(f"Database user {username} exists but CB_CONNECTOR_PASSWORD is blank, and Capella can't reveal it.\n"
                     f"  -> delete {username} in Capella (Settings > Cluster Access) and rerun, or set the password in .env.")
    else:
        password = new_password()
        body = {
            "name": username,
            "password": password,
            "access": [{
                "privileges": ["data_reader"],
                "resources": {"buckets": [{"name": BUCKET, "scopes": [{"name": SCOPE, "collections": [COLLECTION]}]}]},
            }],
        }
        api("POST", f"{base}/users", key, json.dumps(body))
        write_env({"CB_CONNECTOR_USERNAME": username, "CB_CONNECTOR_PASSWORD": password})
        print(f"Database user {username}: created (Read on {BUCKET}.{SCOPE}.{COLLECTION}); password written to .env")

    print("\nNext: make confluent-up   (creates the connector brewpos-orders-source)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ApiError as err:
        sys.exit(f"Capella API error: {err}")
