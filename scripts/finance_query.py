#!/usr/bin/env python3
"""
Story 6: run finance's SQL with DuckDB against the `orders` Iceberg table that Tableflow keeps up to date.

    make finance                                                  # today's sales per store (UTC day)
    make finance DAY=2026-12-16
    make finance OUTAGE="2026-12-16T02:42,2026-12-16T02:56" STORE=10492   # orders made inside a window

DuckDB attaches Tableflow's Iceberg REST catalog with brewpos-flink's Tableflow read key and reads the data files
with vended credentials - no storage keys anywhere. Catalog endpoint and key come from Terraform state.
Story 7 imports run_query(). Never prints a secret.
"""
from __future__ import annotations

import argparse
import datetime
import json
import subprocess
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
TF_DIR = ROOT / "infra" / "confluent"
SQL_DIR = ROOT / "sql"


def connect() -> tuple[duckdb.DuckDBPyConnection, str]:
    out = subprocess.run(["terraform", f"-chdir={TF_DIR}", "output", "-json"], capture_output=True, text=True)
    outputs = json.loads(out.stdout or "{}")
    if "tableflow" not in outputs:
        sys.exit("No Tableflow settings in Terraform state - run: make confluent-up")
    tf, secret = outputs["tableflow"]["value"], outputs["tableflow_api_secret"]["value"]
    con = duckdb.connect()
    for stmt in ("INSTALL iceberg", "LOAD iceberg", "INSTALL httpfs", "LOAD httpfs"):
        con.execute(stmt)
    endpoint = tf["catalog_endpoint"]
    con.execute(f"""CREATE SECRET tableflow (TYPE iceberg, CLIENT_ID '{tf["api_key"]}', CLIENT_SECRET '{secret}',
                    OAUTH2_SERVER_URI '{endpoint}/v1/oauth/tokens', OAUTH2_SCOPE 'catalog')""")
    con.execute(f"ATTACH '' AS tableflow (TYPE iceberg, SECRET tableflow, ENDPOINT '{endpoint}', "
                "ACCESS_DELEGATION_MODE 'vended_credentials')")
    # The finance SQL says `FROM orders`: point that name at the Iceberg table.
    con.execute(f'CREATE VIEW orders AS SELECT * FROM tableflow."{tf["namespace"]}"."{tf["table"]}"')
    return con, tf["namespace"]


def utc(ts: str) -> str:
    """'2026-12-16T02:42', '...Z' or with an offset -> '2026-12-16 02:42:00+00:00' (naive input is UTC)."""
    d = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d.astimezone(datetime.timezone.utc).isoformat(sep=" ")


def run_query(sql_name: str, **params) -> tuple[list[str], list[tuple]]:
    con, _ = connect()
    result = con.execute((SQL_DIR / sql_name).read_text(), params)
    return [d[0] for d in result.description], result.fetchall()


def show(cols: list[str], rows: list[tuple]) -> None:
    text = [[str(v) for v in r] for r in rows]
    widths = [max(len(c), *(len(r[i]) for r in text)) if text else len(c) for i, c in enumerate(cols)]
    print("  ".join(c.ljust(w) for c, w in zip(cols, widths)))
    for r in text:
        print("  ".join(v.ljust(w) for v, w in zip(r, widths)))
    print(f"({len(rows)} rows)")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--day", default=datetime.datetime.now(datetime.timezone.utc).date().isoformat())
    p.add_argument("--outage", help="start,end (ISO, UTC): list the orders made inside this window")
    p.add_argument("--store", default="10492")
    a = p.parse_args()
    try:
        if a.outage:
            start, end = a.outage.split(",")
            show(*run_query("finance_outage_orders.sql", store=a.store, start=utc(start), end=utc(end)))
        else:
            show(*run_query("finance_today.sql", day=a.day))
    except duckdb.CatalogException as e:
        if "does not exist" in str(e):
            sys.exit("The orders Iceberg table isn't there yet: Tableflow writes its first snapshot a few minutes "
                     "after it's enabled. Try again shortly.")
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
