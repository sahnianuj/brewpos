#!/usr/bin/env python3
"""
Confluent Cloud helper for the Act 2 stories (docs/stories/confluent/). Standard library only.

    python3 scripts/confluent.py key     # browser login, then create a Cloud API key you own and put it in .env
    python3 scripts/confluent.py check   # list environments, clusters, Schema Registry and Flink pools
    python3 scripts/confluent.py cost    # daily cost per resource for the last 7 days, and the credit applied
    python3 scripts/confluent.py plan    # terraform plan  (infra/confluent)
    python3 scripts/confluent.py up      # terraform apply, then write the new keys into .env
    python3 scripts/confluent.py down    # terraform destroy all but the environment and cluster, blank those keys
    python3 scripts/confluent.py deploy  # from nothing, unattended: apply, .env, Flink statements, then Tableflow
    python3 scripts/confluent.py destroy [--yes]   # delete EVERYTHING in the org except the Cloud API key in .env

The only variables needed up front are CONFLUENT_CLOUD_API_KEY / CONFLUENT_CLOUD_API_SECRET in .env: a Cloud API key
owned by your own user. `key` creates one: it installs the Confluent CLI into .tools/bin if needed (Confluent's own
installer, no Homebrew or Xcode), logs you in through the browser, and creates the key as you. `deploy` runs `key`
itself when that key is missing or doesn't work. Terraform creates the environment and cluster (infra/confluent).

`up` writes into .env only what the running app needs (the HQ bridge, story 7): the bootstrap server and the HQ
bridge's Kafka and Schema Registry keys. The connector's key stays in Terraform state, where story 2 uses it.

Never prints a secret.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
TF_DIR = ROOT / "infra" / "confluent"
TOOLS_BIN = ROOT / ".tools" / "bin"
CLI_INSTALLER = "https://cnfl.io/cli"
API = "https://api.confluent.cloud"

# Terraform outputs copied into .env, as (output name, .env variable).
ENV_OUTPUTS = [
    ("confluent_bootstrap", "CONFLUENT_BOOTSTRAP"),
    ("confluent_hq_key", "CONFLUENT_HQ_KEY"),
    ("confluent_hq_secret", "CONFLUENT_HQ_SECRET"),
    ("schema_registry_url", "SCHEMA_REGISTRY_URL"),
    ("schema_registry_key", "SCHEMA_REGISTRY_KEY"),
    ("schema_registry_secret", "SCHEMA_REGISTRY_SECRET"),
    ("confluent_observer_key", "CONFLUENT_OBSERVER_KEY"),
    ("confluent_observer_secret", "CONFLUENT_OBSERVER_SECRET"),
]
# Blanked by destroy too: the old hand-made Tableflow key (Terraform makes it now) and a pinned cluster ID.
STALE_ENV = ["CONFLUENT_TABLEFLOW_ADMIN_KEY", "CONFLUENT_TABLEFLOW_ADMIN_SECRET", "CONFLUENT_CLUSTER_ID"]
# The Flink statements a deploy starts, in order (the same files as `make demo-up`).
FLINK_FILES = ["03-orders", "04-sales-per-minute", "05-store-alerts"]

CAPELLA_STEPS = """
Story 2 - the connector isn't created yet: Capella needs a database user and these {count} Confluent egress IPs allowed.
  make capella-connector-access   # does both (with CAPELLA_API_KEY), or prints the Capella UI steps
  make confluent-up               # then creates the connector brewpos-orders-source
"""


# ---------------------------------------------------------------------------------------------------------------- .env
def read_env() -> dict[str, str]:
    if not ENV_FILE.exists():
        sys.exit("Missing .env - run: cp .env.example .env")
    values = {}
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip("'\"")
    return values


def write_env(updates: dict[str, str]) -> None:
    """Set KEY=value for each update: replace the existing line, or append it."""
    lines = ENV_FILE.read_text().splitlines()
    pending = dict(updates)
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if "=" in line and not line.lstrip().startswith("#") and key in pending:
            lines[i] = f"{key}={pending.pop(key)}"
    if pending:
        lines.append("")
        lines.append("# --- Confluent Cloud (written by scripts/confluent.py) ---")
        lines.extend(f"{k}={v}" for k, v in pending.items())
    ENV_FILE.write_text("\n".join(lines) + "\n")


def cloud_credentials(env: dict[str, str]) -> tuple[str, str]:
    key, secret = env.get("CONFLUENT_CLOUD_API_KEY", ""), env.get("CONFLUENT_CLOUD_API_SECRET", "")
    if not key or not secret:
        sys.exit(
            "CONFLUENT_CLOUD_API_KEY / CONFLUENT_CLOUD_API_SECRET are blank in .env.\n"
            "Create one in Confluent Cloud: top-right menu > API keys > + Add API key > My account >\n"
            "Cloud resource management. Paste both values into .env, then run this again."
        )
    return key, secret


# ---------------------------------------------------------------------------------------------------------------- check
def get(path: str, auth: str) -> dict:
    request = urllib.request.Request(API + path, headers={"Authorization": f"Basic {auth}", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        body = json.load(response)
    if isinstance(body, dict) and "data" in body and body["data"] is None:
        body["data"] = []  # Confluent sends "data": null, not [], for an empty list (e.g. no clusters left)
    return body


def delete(path: str, auth: str) -> None:
    """DELETE; a 404 means it's already gone."""
    request = urllib.request.Request(API + path, method="DELETE", headers={"Authorization": f"Basic {auth}"})
    try:
        urllib.request.urlopen(request, timeout=30).close()
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise RuntimeError(f"DELETE {path} -> HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from None


def owner_user_id(env: dict[str, str], auth: str) -> str:
    """u-...: the user who owns the Cloud API key in .env (Terraform makes the Tableflow admin key for this user)."""
    owner = get(f"/iam/v2/api-keys/{env['CONFLUENT_CLOUD_API_KEY']}", auth)["spec"]["owner"]
    if owner.get("kind") != "User":
        sys.exit("The Cloud API key in .env belongs to a service account, not your user - run: make confluent-key")
    return owner["id"]


NO_ACCESS = (
    "FAIL  the Cloud API key logs in but has no access: it can't see any organization or environment.\n"
    "      Fix: make confluent-key  (browser login, then creates a key owned by you and puts it in .env)"
)


def auth_header(env: dict[str, str]) -> tuple[str, str]:
    key, secret = cloud_credentials(env)
    return key, base64.b64encode(f"{key}:{secret}".encode()).decode()


def list_clusters(auth: str) -> list[tuple[str, dict]]:
    """Every Kafka cluster in the organization, as (environment id, cluster)."""
    found = []
    for environment in get("/org/v2/environments?page_size=100", auth)["data"]:
        for cluster in get(f"/cmk/v2/clusters?environment={environment['id']}&page_size=100", auth)["data"]:
            found.append((environment["id"], cluster))
    return found


def check() -> int:
    key, auth = auth_header(read_env())
    try:
        environments = get("/org/v2/environments?page_size=100", auth)["data"]
    except urllib.error.HTTPError as e:
        hint = " - the Cloud API key or secret is wrong, or it is not a Cloud resource management key" if e.code == 401 else ""
        print(f"FAIL  Confluent Cloud API answered HTTP {e.code}{hint}")
        return 1
    except urllib.error.URLError as e:
        print(f"FAIL  cannot reach {API}: {e.reason}")
        return 1
    if not environments:
        print(NO_ACCESS)
        return 1

    print(f"OK    connected to Confluent Cloud with key {key}\n")
    for environment in environments:
        env_id, env_name = environment["id"], environment.get("display_name", "")
        print(f"Environment  {env_name}  ({env_id})")

        clusters = get(f"/cmk/v2/clusters?environment={env_id}&page_size=100", auth)["data"]
        for c in clusters:
            spec, status = c.get("spec", {}), c.get("status", {})
            kind = spec.get("config", {}).get("kind", "?")
            print(
                f"  Kafka cluster    {spec.get('display_name', '')}  ({c['id']})  {kind}, "
                f"{spec.get('cloud', '?')} {spec.get('region', '?')}, {status.get('phase', '?')}"
            )
            print(f"                   bootstrap {spec.get('kafka_bootstrap_endpoint', '?')}")
        if not clusters:
            print("  Kafka cluster    none")

        try:
            registries = get(f"/srcm/v3/clusters?environment={env_id}", auth)["data"]
        except urllib.error.HTTPError:
            registries = []
        for r in registries:
            spec = r.get("spec", {})
            print(f"  Schema Registry  ({r['id']})  {spec.get('package', '')} {spec.get('http_endpoint', '')}".rstrip())
        if not registries:
            print("  Schema Registry  none - enable Stream Governance (Essentials) on this environment")

        for c in clusters:
            try:
                connectors = get(f"/connect/v1/environments/{env_id}/clusters/{c['id']}/connectors?expand=status", auth)
            except urllib.error.HTTPError:
                connectors = {}
            for name, info in connectors.items():
                status = info.get("status", {})
                state = status.get("connector", {}).get("state", "?")
                tasks = ", ".join(t.get("state", "?") for t in status.get("tasks", [])) or "no tasks"
                trace = status.get("connector", {}).get("trace", "")
                print(f"  Connector        {name}  {state} (tasks: {tasks})")
                if trace:
                    print(f"                   {trace.strip().splitlines()[0][:160]}")

        try:
            pools = get(f"/fcpm/v2/compute-pools?environment={env_id}&page_size=100", auth)["data"]
        except urllib.error.HTTPError:
            pools = []
        for p in pools:
            spec = p.get("spec", {})
            print(
                f"  Flink pool       {spec.get('display_name', '')}  ({p['id']})  "
                f"{spec.get('cloud', '')} {spec.get('region', '')}, max {spec.get('max_cfu', '?')} CFU"
            )
        print()
    return 0


def resolve_cluster(env: dict[str, str]) -> tuple[str, str]:
    """(environment id, cluster id): the one cluster in the organization, or CONFLUENT_CLUSTER_ID if set."""
    _, auth = auth_header(env)
    clusters = list_clusters(auth)
    wanted = env.get("CONFLUENT_CLUSTER_ID", "")
    if wanted:
        clusters = [(e, c) for e, c in clusters if c["id"] == wanted]
    if len(clusters) == 1:
        return clusters[0][0], clusters[0][1]["id"]
    if not clusters:
        sys.exit(f"No Kafka cluster {wanted} found - run: make confluent-check" if wanted else NO_ACCESS)
    names = ", ".join(c["id"] for _, c in clusters)
    sys.exit(f"More than one Kafka cluster ({names}): set CONFLUENT_CLUSTER_ID in .env to the one to use.")


def cost() -> int:
    """Daily costs from the Billing API (needs a key with billing access; your own user's key has it)."""
    import datetime

    _, auth = auth_header(read_env())
    end = datetime.date.today() + datetime.timedelta(days=1)
    start = end - datetime.timedelta(days=7)
    try:
        rows = get(f"/billing/v1/costs?start_date={start}&end_date={end}", auth)["data"]
    except urllib.error.HTTPError as e:
        print(f"FAIL  Billing API answered HTTP {e.code} - the key needs OrganizationAdmin or BillingAdmin")
        return 1
    if not rows:
        print("No costs yet - the Billing API lags by up to a day.")
        return 0
    total = credit = 0.0
    print(f"{'day':<11} {'resource':<34} {'line':<22} {'qty':>8} {'unit':<12} {'price':>7} {'amount':>9}")
    for r in sorted(rows, key=lambda r: (r.get("start_date", ""), r.get("line_type", ""))):
        res = r.get("resource") or {}
        name = f"{res.get('display_name', '')} ({res.get('id', '')})" if res else ""
        amount = float(r.get("amount", 0))
        if r.get("line_type") == "PROMO_CREDIT":
            credit += amount
        else:
            total += amount
        print(
            f"{r.get('start_date', ''):<11} {name:<34} {r.get('line_type', ''):<22} {r.get('quantity', ''):>8} "
            f"{r.get('unit', ''):<12} {r.get('price', ''):>7} {amount:>9.2f}"
        )
    print(f"\nLast 7 days: usage ${total:.2f}, promo credit ${credit:.2f}, you pay ${total + credit:.2f}")
    print("Credit balance and expiry aren't in the API: see Billing & payment in the UI.")
    return 0


# ------------------------------------------------------------------------------------------------------------ terraform
def terraform(*args: str, capture: bool = False, tableflow: bool = True) -> subprocess.CompletedProcess:
    env = read_env()
    key, secret = cloud_credentials(env)
    _, auth = auth_header(env)

    process_env = {
        **os.environ,
        "CONFLUENT_CLOUD_API_KEY": key,
        "CONFLUENT_CLOUD_API_SECRET": secret,
        "TF_VAR_owner_user_id": owner_user_id(env, auth),
        # Story 2: the connector is created only once CB_CONNECTOR_PASSWORD is set.
        "TF_VAR_couchbase_seed_nodes": env.get("CB_CONN_STRING", ""),
        "TF_VAR_couchbase_username": env.get("CB_CONNECTOR_USERNAME", ""),
        "TF_VAR_couchbase_password": env.get("CB_CONNECTOR_PASSWORD", ""),
        # Story 6: off only for a deploy's first apply, before Flink has created `orders`.
        "TF_VAR_enable_tableflow": "true" if tableflow else "false",
    }
    if not (TF_DIR / ".terraform").exists():
        subprocess.run(["terraform", f"-chdir={TF_DIR}", "init", "-input=false"], env=process_env, check=True)
    return subprocess.run(
        ["terraform", f"-chdir={TF_DIR}", *args], env=process_env, check=True, capture_output=capture, text=True
    )


def state_list() -> list[str]:
    if not any(TF_DIR.glob("terraform.tfstate")):
        return []
    out = subprocess.run(["terraform", f"-chdir={TF_DIR}", "state", "list"], capture_output=True, text=True)
    return out.stdout.split() if out.returncode == 0 else []


def guard_old_state() -> None:
    """State from before Terraform owned the cluster would make apply build a second cluster next to the old one."""
    managed = [r for r in state_list() if not r.startswith("data.")]
    if managed and "confluent_kafka_cluster.main" not in managed:
        sys.exit(
            "Terraform state is from before infra/confluent managed the environment and cluster: applying now would\n"
            "create a second cluster next to the old one. Run `make confluent-destroy` first, then deploy again."
        )


def write_outputs() -> dict:
    outputs = json.loads(terraform("output", "-json", capture=True).stdout)
    write_env({var: outputs[name]["value"] for name, var in ENV_OUTPUTS})
    return outputs


def up() -> int:
    guard_old_state()
    terraform("apply")
    outputs = write_outputs()
    print("\nWrote to .env: " + ", ".join(var for _, var in ENV_OUTPUTS))
    print(f"Connector key (kept in Terraform state for story 2): {outputs['confluent_connector_key']['value']}")
    print(f"Flink pool: {outputs['confluent_flink_pool_id']['value']}")
    print(f"Schema Registry: {outputs['confluent_schema_registry_id']['value']}")
    print(f"Service accounts: {outputs['service_account_ids']['value']}")
    cidrs = outputs["connect_egress_cidrs"]["value"]
    connector = outputs["couchbase_connector_id"]["value"]
    if connector:
        print(f"Couchbase source connector: {connector} - watch it with: make confluent-tail")
        print(f"Capella must allow these Confluent egress addresses: {', '.join(cidrs)}")
    else:
        print(CAPELLA_STEPS.format(count=len(cidrs)))
    return 0


KEEP_ON_DOWN = {"confluent_environment.env", "confluent_kafka_cluster.main"}


def down() -> int:
    """Destroy everything Terraform made except the environment and cluster (story 9: stop billing between runs)."""
    guard_old_state()
    targets = [r for r in state_list() if not r.startswith("data.") and r not in KEEP_ON_DOWN]
    if not targets:
        print("Nothing to destroy besides the environment and cluster (use make confluent-destroy for those).")
        return 0
    terraform("destroy", *(f"-target={r}" for r in targets))
    write_env({var: "" for _, var in ENV_OUTPUTS})
    print("\nBlanked in .env: " + ", ".join(var for _, var in ENV_OUTPUTS))
    print("The environment and cluster are kept (they still bill). make confluent-destroy deletes them.")
    return 0


# --------------------------------------------------------------------------------------------------------------- deploy
def apply_with_retry(tableflow: bool, attempts: int = 3) -> None:
    """Fresh role bindings, keys and Schema Registry can take a minute to be usable: a 403 or not-found on the first
    try is normal, and a rerun picks up where it stopped."""
    for attempt in range(1, attempts + 1):
        try:
            terraform("apply", "-auto-approve", "-input=false", tableflow=tableflow)
            return
        except subprocess.CalledProcessError:
            if attempt == attempts:
                raise
            print(f"\nApply failed (attempt {attempt} of {attempts}); waiting 60 s for Confluent to catch up, then again ...\n")
            time.sleep(60)


def cloud_key_works(env: dict[str, str]) -> bool:
    """The key logs in and belongs to a user (an empty organization is fine: that's the state after destroy)."""
    if not env.get("CONFLUENT_CLOUD_API_KEY") or not env.get("CONFLUENT_CLOUD_API_SECRET"):
        return False
    try:
        _, auth = auth_header(env)
        get("/org/v2/environments?page_size=1", auth)
        return get(f"/iam/v2/api-keys/{env['CONFLUENT_CLOUD_API_KEY']}", auth)["spec"]["owner"].get("kind") == "User"
    except (urllib.error.URLError, KeyError):
        return False


def deploy() -> int:
    """Everything from nothing, no prompts: the Cloud key if needed, Terraform, .env, Flink, then Tableflow."""
    started = time.monotonic()
    if not cloud_key_works(read_env()):
        print("\nThe Cloud API key in .env is missing or doesn't work: creating one (browser login) ...\n")
        key()  # its closing check() fails on an empty org, so judge by the key itself
        if not cloud_key_works(read_env()):
            return 1
    guard_old_state()

    step = lambda n, text: print(f"\n==== {n}/4  {text}\n")
    step(1, "Terraform: environment, cluster, Flink pool, service accounts, access, keys, orders.raw, connector")
    apply_with_retry(tableflow="confluent_tableflow_topic.orders[0]" in state_list())
    outputs = write_outputs()
    print("Wrote to .env: " + ", ".join(var for _, var in ENV_OUTPUTS))
    if not outputs["couchbase_connector_id"]["value"]:
        print(CAPELLA_STEPS.format(count=len(outputs["connect_egress_cidrs"]["value"])))

    step(2, "Flink statements: " + ", ".join(FLINK_FILES))
    for name in FLINK_FILES:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "flink.py"), "up", name], check=True)

    step(3, "Tableflow on orders (needs the topic Flink just created)")
    apply_with_retry(tableflow=True)

    step(4, "Check")
    write_outputs()
    check()
    minutes = (time.monotonic() - started) / 60
    print(f"Deployed in {minutes:.1f} min. Next: make hq-destroy (stops a bridge still on the old keys), make hq, then make demo-preflight.")
    return 0


# -------------------------------------------------------------------------------------------------------------- destroy
def wait_gone(path: str, auth: str, what: str, timeout: int = 900) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            get(path, auth)
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                return
            raise
        time.sleep(15)
    raise RuntimeError(f"{what} still exists after {timeout // 60} min")


def flink_statement_client():
    """scripts/flink.py's client, if Terraform state still has the Flink key; else None (deleting the pool stops them)."""
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import flink

        return flink.Flink(flink.settings())
    except (SystemExit, Exception):
        return None


def destroy(assume_yes: bool) -> int:
    """Delete everything in the Confluent org - Terraform-made or made by hand - except the Cloud API key in .env."""
    env = read_env()
    cloud_key, auth = auth_header(env)

    plan: list[tuple[str, str, str]] = []  # (what, display, DELETE path); environments last within their own group
    environments = get("/org/v2/environments?page_size=100", auth)["data"]
    clusters, pools = [], []
    for e in environments:
        eid = e["id"]
        for c in get(f"/cmk/v2/clusters?environment={eid}&page_size=100", auth)["data"]:
            clusters.append((eid, c))
            try:
                connectors = get(f"/connect/v1/environments/{eid}/clusters/{c['id']}/connectors", auth)
            except urllib.error.HTTPError:
                connectors = []
            for name in connectors:
                plan.append(("Connector", f"{name} (on {c['id']})", f"/connect/v1/environments/{eid}/clusters/{c['id']}/connectors/{name}"))
        try:
            pools += [(eid, p) for p in get(f"/fcpm/v2/compute-pools?environment={eid}&page_size=100", auth)["data"]]
        except urllib.error.HTTPError:
            pass
    for eid, p in pools:
        plan.append(("Flink pool", f"{p['spec'].get('display_name', '')} ({p['id']})", f"/fcpm/v2/compute-pools/{p['id']}?environment={eid}"))
    for eid, c in clusters:
        plan.append(("Kafka cluster", f"{c['spec'].get('display_name', '')} ({c['id']})", f"/cmk/v2/clusters/{c['id']}?environment={eid}"))
    # Confluent refuses to delete an organization's last environment (400), so one is kept, emptied of everything:
    # the one named `default` if there is one (deploy makes its own `brewpos` environment next to it).
    kept_env = next((e for e in environments if e.get("display_name") == "default"), environments[0] if environments else None)
    for e in environments:  # a Schema Registry can't be deleted on its own (405): it goes with its environment
        if e is kept_env:
            continue
        plan.append(("Environment", f"{e.get('display_name', '')} ({e['id']}), with its Schema Registry", f"/org/v2/environments/{e['id']}"))
    # Service accounts before keys: deleting an account deletes its keys, while deleting a key whose cluster is
    # already gone is refused (403). Only keys owned by people are deleted one by one.
    service_accounts = get("/iam/v2/service-accounts?page_size=100", auth)["data"]
    for sa in service_accounts:
        plan.append(("Service account", f"{sa['display_name']} ({sa['id']})", f"/iam/v2/service-accounts/{sa['id']}"))
    sa_ids = {sa["id"] for sa in service_accounts}
    for k in get("/iam/v2/api-keys?page_size=100", auth)["data"]:
        spec = k["spec"]
        if k["id"] == cloud_key or spec["owner"]["id"] in sa_ids:
            continue
        label = spec.get("display_name") or spec.get("description") or "(no name)"
        plan.append(("API key", f"{k['id']} {label}, owner {spec['owner']['id']}", f"/iam/v2/api-keys/{k['id']}"))

    print("Destroy deletes everything in this Confluent Cloud organization:\n")
    for what, display, _ in plan:
        print(f"  {what:<16} {display}")
    print(f"\n  Kept: the Cloud API key {cloud_key} in .env (deploy needs it). Capella's allowlist and kafka-connector user are kept too.")
    if kept_env:
        print(f"  Kept, emptied: environment {kept_env.get('display_name', '')} ({kept_env['id']}) - Confluent requires one per organization.")
    print("  Local: Terraform state in infra/confluent is removed; the Confluent values in .env are blanked.")
    if not plan:
        print("\nNothing to delete in Confluent Cloud.")
    elif not assume_yes:
        if not sys.stdin.isatty():
            sys.exit("\nNot a terminal: rerun with --yes (make confluent-destroy YES=1) to confirm.")
        if input("\nType 'delete' to delete all of the above: ").strip() != "delete":
            print("Cancelled - nothing was deleted.")
            return 1

    flink = flink_statement_client()
    if flink:  # statements first, so nothing is still running when the pool goes
        try:
            for stmt in flink.call("GET", "?page_size=100").get("data", []):
                flink.call("DELETE", f"/{stmt['name']}")
                print(f"Deleted Flink statement {stmt['name']}")
        except SystemExit as e:
            print(f"Couldn't delete the Flink statements ({e}); deleting the pool and environment removes them.")

    failed = []
    for what, display, path in plan:
        try:
            if what == "Environment":  # its clusters must be gone first
                eid = path.rsplit("/", 1)[1]
                for ceid, c in clusters:
                    if ceid == eid:
                        wait_gone(f"/cmk/v2/clusters/{c['id']}?environment={eid}", auth, f"cluster {c['id']}")
            delete(path, auth)
            print(f"Deleted {what.lower()} {display}")
        except (RuntimeError, urllib.error.URLError) as e:
            failed.append(f"{what} {display}: {e}")
            print(f"FAILED  {what.lower()} {display}: {e}")

    for f in TF_DIR.glob("terraform.tfstate*"):
        f.unlink()
    present = read_env()
    blanked = [v for _, v in ENV_OUTPUTS] + [v for v in STALE_ENV if v in present]
    write_env({var: "" for var in blanked})
    print("\nRemoved Terraform state; blanked in .env: " + ", ".join(blanked))
    if failed:
        print(f"\n{len(failed)} deletion(s) failed - fix them in the UI or run make confluent-destroy again:")
        print("\n".join(f"  {f}" for f in failed))
        return 1
    print("\nConfluent Cloud is empty apart from your Cloud API key. Rebuild with: make confluent-deploy")
    return 0


# ----------------------------------------------------------------------------------------------------------------- key
def confluent_cli() -> str:
    """Path to the Confluent CLI: on PATH, or installed into .tools/bin with Confluent's installer."""
    for candidate in (TOOLS_BIN / "confluent", *(Path(d) / "confluent" for d in os.environ.get("PATH", "").split(":") if d)):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    print(f"Installing the Confluent CLI into {TOOLS_BIN.relative_to(ROOT)} ...")
    TOOLS_BIN.mkdir(parents=True, exist_ok=True)
    installer = subprocess.run(["curl", "-sSL", "--http1.1", CLI_INSTALLER], check=True, capture_output=True).stdout
    subprocess.run(["sh", "-s", "--", "-b", str(TOOLS_BIN), "latest"], input=installer, check=True)
    return str(TOOLS_BIN / "confluent")


def key() -> int:
    cli = confluent_cli()
    env = read_env()
    old_key = env.get("CONFLUENT_CLOUD_API_KEY", "")

    print("Logging in to Confluent Cloud (a browser window opens) ...")
    subprocess.run([cli, "login", "--save"], check=True)

    if old_key:  # say who owns the key that doesn't work, so it can be deleted
        described = subprocess.run([cli, "api-key", "describe", old_key, "-o", "json"], capture_output=True, text=True)
        if described.returncode == 0:
            info = json.loads(described.stdout)
            info = info[0] if isinstance(info, list) else info
            owner = info.get("owner_resource_id") or info.get("owner") or "?"
            print(f"Old key {old_key} is owned by {owner}. Delete it later with: {cli} api-key delete {old_key}")

    created = subprocess.run(
        [cli, "api-key", "create", "--resource", "cloud", "--description", "BrewPOS Terraform (make confluent-key)", "-o", "json"],
        check=True, capture_output=True, text=True,
    )
    new = json.loads(created.stdout)
    new_key = new.get("api_key") or new.get("key")
    new_secret = new.get("api_secret") or new.get("secret")
    if not new_key or not new_secret:
        sys.exit("The CLI created a key but its output had no api_key/api_secret - copy it from the Confluent UI instead.")
    write_env({"CONFLUENT_CLOUD_API_KEY": new_key, "CONFLUENT_CLOUD_API_SECRET": new_secret})
    print(f"Created Cloud API key {new_key} owned by your user and wrote it to .env.\n")
    return check()


def main() -> int:
    commands = {"key": key, "check": check, "cost": cost, "plan": lambda: terraform("plan").returncode, "up": up,
                "down": down, "deploy": deploy, "destroy": lambda: destroy("--yes" in sys.argv[2:])}
    if len(sys.argv) < 2 or sys.argv[1] not in commands or (sys.argv[2:] and sys.argv[1:] != ["destroy", "--yes"]):
        sys.exit(__doc__)
    try:
        return commands[sys.argv[1]]()
    except subprocess.CalledProcessError as e:
        return e.returncode


if __name__ == "__main__":
    sys.exit(main())
