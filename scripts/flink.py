#!/usr/bin/env python3
"""
Run Confluent Cloud Flink SQL for the Act 2 stories. Standard library only.

    make flink-up FILE=03-orders           # apply flink/03-orders.sql (tables, then long-running INSERTs)
    make flink-sql SQL="SELECT ..."        # one-off streaming query: prints up to ROWS rows (default 20), then deletes it
    make flink-sql SQL="..." SNAPSHOT=1    # bounded snapshot query (sql.snapshot.mode=now): final, exact answers
    make flink-status                      # every statement in the environment: name, phase, detail
    make flink-down FILE=03-orders         # stop and delete the file's named statements (tables and topics stay)

A .sql file is a list of statements, each ending with a line that ends in `;` (an EXECUTE STATEMENT SET block ends
at its `END;` line). Each statement must be
preceded by a `-- name: <statement-name>` comment, and optionally `-- set: <property> = <value>` lines (statement
properties, e.g. sql.tables.scan.idle-timeout). DDL (CREATE/ALTER) is run and waited for. Anything else (INSERT)
is started and left running. Re-applying a file deletes and recreates each named statement, so an INSERT restarts.

Statements run as brewpos-flink in brewpos-pool. Connection details and the Flink API key come from Terraform state
(`terraform output` in infra/confluent), so nothing extra is needed in .env. Never prints a secret.
"""
from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TF_DIR = ROOT / "infra" / "confluent"
SQL_DIR = ROOT / "flink"
PROPERTIES = {"sql.local-time-zone": "UTC"}


# ------------------------------------------------------------------------------------------------------------ settings
def settings() -> dict:
    out = subprocess.run(["terraform", f"-chdir={TF_DIR}", "output", "-json"], capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit("Can't read Terraform outputs - run: make confluent-up")
    outputs = json.loads(out.stdout)
    if "flink" not in outputs:
        sys.exit("No Flink settings in Terraform state yet - run: make confluent-up")
    cfg = dict(outputs["flink"]["value"])
    cfg["api_secret"] = outputs["flink_api_secret"]["value"]
    return cfg


class Flink:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.base = (f"{cfg['rest_endpoint'].rstrip('/')}/sql/v1/organizations/{cfg['organization_id']}"
                     f"/environments/{cfg['environment_id']}/statements")
        self.auth = base64.b64encode(f"{cfg['api_key']}:{cfg['api_secret']}".encode()).decode()

    def call(self, method: str, path: str = "", body: dict | None = None) -> dict:
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        req.add_header("Authorization", f"Basic {self.auth}")
        req.add_header("Accept", "application/json")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read().decode()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 404 and method in ("GET", "DELETE"):
                return {}
            raise SystemExit(f"Flink API {method} {path or '/'} -> HTTP {e.code}: {e.read().decode(errors='replace')[:600]}")

    def create(self, name: str, sql: str, snapshot: bool = False, props: dict | None = None) -> dict:
        extra = {**({"sql.snapshot.mode": "now"} if snapshot else {}), **(props or {})}
        return self.call("POST", "", {
            "name": name,
            "spec": {
                "statement": sql,
                "properties": {**PROPERTIES, **extra, "sql.current-catalog": self.cfg["catalog"],
                               "sql.current-database": self.cfg["database"]},
                "compute_pool_id": self.cfg["compute_pool_id"],
                "principal": self.cfg["principal"],
                "stopped": False,
            },
        })

    def get(self, name: str) -> dict:
        return self.call("GET", f"/{name}")

    def delete(self, name: str) -> None:
        if self.get(name):
            self.call("DELETE", f"/{name}")
            for _ in range(60):
                if not self.get(name):
                    return
                time.sleep(1)

    def wait(self, name: str, until: tuple[str, ...], timeout: int = 300) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            st = self.get(name).get("status", {})
            phase = st.get("phase", "?")
            if phase in until or phase == "FAILED":
                return st
            time.sleep(2)
        return {"phase": "TIMEOUT", "detail": f"still not {until} after {timeout}s"}

    def results(self, name: str, limit: int) -> tuple[list[str], list[list]]:
        st = self.get(name).get("status", {})
        cols = [c["name"] for c in st.get("traits", {}).get("schema", {}).get("columns", [])]
        bounded = st.get("traits", {}).get("is_bounded", False)
        rows, path, idle = [], f"/{name}/results", 0
        while idle < 15:
            page = self.call("GET", path)
            data = page.get("results", {}).get("data", []) or []
            for item in data:
                op = item.get("op", 0)  # 0 insert, 1 update-before, 2 update-after, 3 delete
                row = item.get("row", [])
                if op in (0, 2):
                    rows.append(row)
                elif row in rows:
                    rows.remove(row)
            nxt = page.get("metadata", {}).get("next", "")
            if not nxt:                       # no more pages: the result is complete
                break
            path = f"/{name}/results?" + nxt.split("?", 1)[1]
            if not bounded and len(rows) >= limit:
                break
            if data:
                idle = 0
            else:
                idle += 1
                time.sleep(1)
        return cols, rows[:limit]


# ------------------------------------------------------------------------------------------------------------- parsing
def parse(path: Path) -> list[tuple[str, str, dict]]:
    text = path.read_text()
    statements, name, buf, props = [], None, [], {}
    for line in text.splitlines():
        m = re.match(r"\s*--\s*name:\s*([a-z0-9-]+)\s*$", line)
        if m:
            name = m.group(1)
            continue
        m = re.match(r"\s*--\s*set:\s*([a-z0-9.\-]+)\s*=\s*(.+?)\s*$", line)
        if m:
            props[m.group(1)] = m.group(2).strip("'\"")
            continue
        if line.strip().startswith("--") and not buf:
            continue
        buf.append(line)
        block = "\n".join(buf).upper()
        in_set = "STATEMENT SET" in block and not re.search(r"^\s*END\s*;\s*$", line, re.I)
        if line.rstrip().endswith(";") and not in_set:
            sql = "\n".join(buf).strip().rstrip(";").strip()
            buf = []
            if not sql:
                continue
            if not name:
                sys.exit(f"{path.name}: statement without a preceding '-- name:' comment:\n{sql[:200]}")
            statements.append((name, sql, props))
            name, props = None, {}
    return statements


def is_ddl(sql: str) -> bool:
    body = "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--")).lstrip().upper()
    return body.startswith(("CREATE", "ALTER", "DROP"))


# ------------------------------------------------------------------------------------------------------------ commands
def sql_file(name: str) -> Path:
    path = SQL_DIR / (name if name.endswith(".sql") else f"{name}.sql")
    if not path.exists():
        sys.exit(f"No such file: {path.relative_to(ROOT)}")
    return path


def up(file: str) -> int:
    f = Flink(settings())
    for name, sql, props in parse(sql_file(file)):
        f.delete(name)
        f.create(name, sql, props=props)
        if is_ddl(sql):
            st = f.wait(name, ("COMPLETED",))
            print(f"{name:<36} {st.get('phase')}  {st.get('detail', '')[:200]}")
            if st.get("phase") != "COMPLETED":
                return 1
        else:
            st = f.wait(name, ("RUNNING",))
            print(f"{name:<36} {st.get('phase')}  {st.get('detail', '')[:200]}")
            if st.get("phase") != "RUNNING":
                return 1
    return 0


def down(file: str) -> int:
    f = Flink(settings())
    for name, _, _ in parse(sql_file(file)):
        f.delete(name)
        print(f"{name:<36} deleted")
    return 0


def query(sql: str, limit: int, snapshot: bool = False) -> int:
    f = Flink(settings())
    name = f"adhoc-{uuid.uuid4().hex[:10]}"
    f.create(name, sql, snapshot)
    try:
        st = f.wait(name, ("RUNNING", "COMPLETED"))
        if st.get("phase") not in ("RUNNING", "COMPLETED"):
            print(f"{st.get('phase')}: {st.get('detail', '')}")
            return 1
        cols, rows = f.results(name, limit)
        if cols:
            widths = [max(len(str(c)), *(len(str(r[i])) for r in rows)) if rows else len(str(c)) for i, c in enumerate(cols)]
            print("  ".join(str(c).ljust(w) for c, w in zip(cols, widths)))
            for r in rows:
                print("  ".join(str(v).ljust(w) for v, w in zip(r, widths)))
        print(f"({len(rows)} rows)" if cols else st.get("detail", "done"))
    finally:
        f.delete(name)
    return 0


def status() -> int:
    f = Flink(settings())
    page = f.call("GET", "?page_size=100")
    for s in page.get("data", []):
        st = s.get("status", {})
        print(f"{s.get('name', ''):<36} {st.get('phase', ''):<10} {st.get('detail', '')[:120]}")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    cmd = args[0]
    if cmd == "up" and len(args) == 2:
        return up(args[1])
    if cmd == "down" and len(args) == 2:
        return down(args[1])
    if cmd in ("sql", "snapshot") and len(args) >= 2:
        return query(args[1], int(args[2]) if len(args) > 2 else 20, snapshot=(cmd == "snapshot"))
    if cmd == "status":
        return status()
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
