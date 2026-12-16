# Confluent Cloud resources (Act 2)

This folder holds the Terraform for BrewPOS's Confluent Cloud setup: everything head office needs to see every sale as it happens. The plan and the stories behind it are in [docs/stories/confluent/](../../docs/stories/confluent/README.md). This page explains **what** gets created and **why**.

```
make confluent-deploy    # from nothing, no prompts: everything below + Flink statements + Tableflow, keys into .env
make confluent-destroy  # delete EVERYTHING in the Confluent org (cluster, env, hand-made leftovers) except the Cloud key
make confluent-key     # once: browser login, creates a Cloud API key you own, writes it to .env (deploy runs it if needed)
make confluent-check   # proves the key works; lists environments, clusters, Schema Registry, Flink pools
make confluent-cost    # daily cost per resource, last 7 days, and the trial credit applied
make confluent-tail    # watch a topic read-only (TOPIC=orders.raw FROM=latest|beginning FULL=1)
make capella-connector-access  # story 2: allow Confluent's connector IPs in Capella + create its read-only DB user
make flink-up FILE=03-orders   # apply a flink/*.sql file (tables, then long-running statements); flink-down removes them
make flink-sql SQL="..."      # one-off Flink query, results printed
make flink-status              # every Flink statement and its phase
make finance                   # story 6: finance's sales per store, read by DuckDB from the orders Iceberg table (DAY=, or OUTAGE="start,end" STORE=)
make confluent-plan    # preview what Terraform would change
make confluent-up      # create everything below, then write the HQ bridge's keys into .env
make confluent-down    # remove everything below except the environment and cluster (see Teardown)
```

The Confluent targets run through [scripts/confluent.py](../../scripts/confluent.py). It uses only the Python standard library, reads `.env`, finds the cluster through the Confluent API, and never prints a secret.

## How the pieces fit

```
                      Capella (AWS us-east-2)
                              │  brew.pos.orders
                              ▼
               ┌──────── Couchbase source connector ────────┐   runs as brewpos-connector
               │                                            │
   Kafka cluster brewPOS-demo (Standard, AWS us-east-2)     │
               │                                            │
               ▼                                            │
          orders.raw ──► Flink statements (brewpos-pool) ───┘   run as brewpos-flink
                              │
          ┌───────────┬───────┴─────────────┬──────────────┐
          ▼           ▼                     ▼              ▼
       orders     orders.dlq   sales_per_store_minute  store_alerts
          │                                 │              │
          └─────────────────┬───────────────┴──────────────┘
                            ▼
                HQ bridge (FastAPI, story 7)                      reads as brewpos-hq-bridge
                            ▼
                React "Head Office" view (story 8)

   Schema Registry (AWS us-east-2) holds the schemas for every topic above.
```

Each program that touches Kafka has its **own service account**, and each account can reach only the topics it needs. If one key leaks, the damage stays small. That's the least-privilege story in the deck (slide 18).

## Environment, cluster and Schema Registry

Terraform creates these too (since 2026-12-15; before that they were made by hand and only read):

| Resource | Name | What it is |
|---|---|---|
| Environment | `brewpos` (also the Flink catalog) | Confluent's folder for clusters, Schema Registry and Flink pools, with Stream Governance Essentials. |
| Kafka cluster | `brewPOS-demo` (also the Flink database) | Standard, single zone, AWS us-east-2, internet networking. Stores the topics. |
| Schema Registry | read after the cluster | Comes with the environment, placed in the region of its first cluster: AWS us-east-2 now, where the old one had been stuck on GCP. |

**Why AWS us-east-2:** Capella runs in AWS US East (Ohio). Keeping Kafka in the same cloud and region keeps the connector's traffic local: no cross-cloud egress charges, and no extra latency in the numbers we measure for the deck.

**Why Standard:** it's the cheapest cluster type that supports all three of custom connectors, Tableflow and role-based access on topics, and it comes with an uptime SLA. Confirmed for AWS us-east-2 on 2026-12-15 against [Confluent's regions page](https://docs.confluent.io/cloud/current/clusters/regions.html).

## What `make confluent-up` creates

### Flink compute pool: `brewpos-pool`
- **What:** the compute that runs Flink SQL statements: AWS us-east-2, max 5 CFU (the smallest size).
- **Why:** story 3 uses Flink to turn raw Capella documents into typed, keyed order events. Stories 4 and 5 use it for sales per minute and quiet-store alerts. A pool must be in the same cloud and region as the cluster it reads.
- **Cost:** billed only for the CFUs its running statements use, so an idle pool costs nothing.
- **Note:** Confluent may auto-create a `default` pool in the environment. It's not managed here; `make confluent-destroy` deletes it.

### Service accounts
Non-human identities. Each one gets its own access and its own keys.

| Account | Used by | Story |
|---|---|---|
| `brewpos-connector` | The Couchbase source connector that copies Capella orders into Kafka | 2 |
| `brewpos-flink` | The Flink statements that shape and aggregate orders | 3–5 |
| `brewpos-hq-bridge` | The FastAPI service that streams topics to the Head Office screen | 7 |
| `brewpos-observer` | `make confluent-tail` and the latency measurements: read-only on every BrewPOS topic | 2–9 |

### Role bindings (who can do what)
Each binding grants one role, to one account, on one resource. Defined in `locals.bindings` in [main.tf](main.tf). There are 80 in total.

| Account | Role | On | Why |
|---|---|---|---|
| connector | DeveloperManage, DeveloperWrite | topic `orders.raw` | Create and write the raw topic. Nothing else. |
| connector | DeveloperWrite | subject `orders.raw-value` | Register the raw value's schema, if the connector uses one. |
| flink | FlinkDeveloper | the environment | Run statements in the compute pool. |
| flink | DeveloperRead | topic `orders.raw` and subject `orders.raw-value` | Read the input. |
| flink | DeveloperManage, DeveloperRead, DeveloperWrite | its output topics (`flink_outputs` in main.tf): `orders`, `orders.dlq`, `sales_per_store_minute`, `store_activity`, `store_alerts`, `sales_per_store_minute_window` | Create its output topics, write them, and read them back (later statements read `orders`). |
| flink | DeveloperRead, DeveloperWrite, ResourceOwner | subjects `<topic>-key` and `<topic>-value` for those topics | Register the output schemas. ResourceOwner is needed because `DROP TABLE` deletes the subjects too; without it the drop silently fails and a redeploy replays into the old topic. |
| flink | DeveloperWrite | transactional IDs starting `_confluent-flink_` | Flink writes with Kafka transactions, so a record counts once even after a restart. |
| hq-bridge | DeveloperRead | topics `orders`, `sales_per_store_minute`, `store_alerts` and their key and value subjects | Read what head office shows. **No write anywhere, and no access to `orders.raw`.** |
| hq-bridge | DeveloperRead | consumer groups starting `hq-bridge` | Track its reading position. |
| observer | DeveloperRead | topic `orders.raw`, every Flink output topic, and consumer groups starting `brewpos-observer` | Watch any topic for testing and measuring. Never writes. |

**Why apply is slow:** after creating each binding, the provider waits until it has taken effect across Confluent Cloud, which takes about 40–90 seconds per binding. A first apply takes about 5–8 minutes. The wait is deliberate: it prevents a 403 when the topic is created next.

### API keys
A key and secret pair, owned by one service account and valid for one resource.

| Key | Owner | Works on | Where the secret goes |
|---|---|---|---|
| `brewpos-connector-kafka` | connector | the Kafka cluster | Terraform state only. Story 2 uses it from there to create the connector. |
| `brewpos-hq-bridge-kafka` | hq-bridge | the Kafka cluster | `.env`: `CONFLUENT_HQ_KEY` / `CONFLUENT_HQ_SECRET` |
| `brewpos-hq-bridge-schema-registry` | hq-bridge | Schema Registry | `.env`: `SCHEMA_REGISTRY_KEY` / `SCHEMA_REGISTRY_SECRET` |
| `brewpos-observer-kafka` | observer | the Kafka cluster | `.env`: `CONFLUENT_OBSERVER_KEY` / `CONFLUENT_OBSERVER_SECRET` |
| `brewpos-flink-region` | flink | the Flink region (AWS us-east-2) | Terraform state only: `scripts/flink.py` reads it with `terraform output`, along with the REST endpoint, organization, pool and principal (output `flink`). |
| `brewpos-tableflow` | flink | Tableflow (reads the `orders` Iceberg table) | Terraform state only: `scripts/finance_query.py` reads it with the catalog endpoint (output `tableflow`). |
| `brewpos-tableflow-admin` | **your user** (the owner of the Cloud API key) | Tableflow | Terraform state only. Enabling Tableflow on a topic returned 403 for a service-account key, so this one is yours. Used only for the Tableflow topic. |

Flink statements are submitted with the `brewpos-flink-region` key and run as `brewpos-flink`. The SQL lives in `flink/*.sql`, not in Terraform: tables and long-running INSERTs don't fit Terraform's replace-on-change model.

### Topic: `orders.raw`
- **What:** the landing topic for raw order documents from Capella. 6 partitions, keyed by `store_id`, so each store's orders stay in order on one partition.
- **Why here:** story 2 needs it, and creating it with the **connector's own key** proves that key and its bindings work before any connector exists.
- The other four topics (`orders`, `orders.dlq`, `sales_per_store_minute`, `store_alerts`) aren't created here. Flink creates them in stories 3–5, because their schema comes from the SQL that fills them.

### Couchbase source connector: `brewpos-orders-source` (story 2)
- **What:** Confluent's **fully managed** `CouchbaseSource` connector. It streams `brew.pos.orders` from Capella over DCP into `orders.raw`. The value is the document's raw JSON, and the key is its document ID. It starts from now, and after a restart it resumes from its saved offset.
- **Why managed:** it needs no plugin upload and no Docker, and Confluent runs it. That's the customer architecture: capture from the system of record, with no change to the POS.
- **Created only when** `CB_CONNECTOR_PASSWORD` is set in `.env` (Terraform `count`). It runs with `brewpos-connector`'s Kafka key.
- **Networking:** it reaches Capella over the internet from Confluent's connector egress IPs. `data.confluent_ip_addresses.connect_egress` looks them up (19 addresses in AWS us-east-2), and `make capella-connector-access` adds them to Capella's allowlist.
- **Cost:** billed per task-hour plus throughput while it runs (1 task). Check with `make confluent-cost`.

### Tableflow on `orders` (story 6)
- **What:** `confluent_tableflow_topic.orders` keeps the `orders` topic as an **Iceberg table** in Confluent-managed storage, published through Tableflow's Iceberg REST catalog (namespace = the cluster ID, table `orders`).
- **Why:** finance queries the day's orders with plain SQL (DuckDB on the laptop) with no ETL. DuckDB gets **vended credentials** from the catalog, so there are no storage keys anywhere.
- **Created on the second apply of a deploy:** the `orders` topic must exist first, and Flink creates it (`enable_tableflow`).
- **Cost:** billed per topic-hour and per GB converted while enabled. Check with `make confluent-cost`.

## Keys and secrets

| What | Where | Committed? |
|---|---|---|
| Cloud API key (`CONFLUENT_CLOUD_API_KEY` / `_SECRET`) | `.env`. Created by `make confluent-key`, owned by your user. Terraform uses it to create everything above. | No |
| HQ bridge keys, bootstrap server, Schema Registry URL | `.env`. Written by `make confluent-up`. | No |
| Every secret Terraform created, including the connector key | `infra/confluent/terraform.tfstate` (local) | No: git-ignored. **Never share it.** |
| Provider version pin | `.terraform.lock.hcl` | Yes |

## Cost

| Item | Bills |
|---|---|
| Kafka cluster (Standard, minimum 1 eCKU) | By the hour from creation, **even when idle**. This is the main cost. |
| Flink pool | Only while statements run. |
| Couchbase source connector | Per task-hour plus throughput, while it runs. |
| Tableflow | Per topic-hour plus per GB converted, while enabled on `orders`. |
| Schema Registry Essentials | Free up to its schema limit. |
| Service accounts, role bindings, API keys, an empty topic | Free. |

Everything runs on trial credits. Measured base rate: **$0.75 per eCKU-hour** (about $18 a day). Run `make confluent-cost` to see what each resource has cost, and see [measurements.md](../../docs/stories/confluent/measurements.md).

## Destroy and fresh deploy

**`make confluent-destroy`** lists everything in the Confluent org, then deletes it once you type `delete` (`YES=1` skips the question):
Flink statements, connectors, Flink pools (the auto-created one too), Kafka clusters, environments (and their Schema Registry), every API key and every service account, whether Terraform or a person made it. The one exception is an environment named `default`, which is emptied but kept: Confluent refuses to delete an organization's last environment. It should cost nothing; deploy creates its own `brewpos` environment next to it. It keeps only the Cloud API key in `.env`, because deploy needs it. Then it removes the local Terraform state and blanks the Confluent values in `.env`. Capella's IP allowlist and `kafka-connector` user aren't touched: the egress IPs depend only on the region, so they stay valid. To delete the Cloud key as well: top-right menu > API keys.

**`make confluent-deploy`** builds it all again without prompts, in about 10–15 minutes:
1. checks the Cloud API key (runs `make confluent-key` if it's missing or broken);
2. `terraform apply`: environment, cluster, Schema Registry lookup, pool, service accounts, bindings, keys, `orders.raw` and the connector (retried after a minute if a fresh binding isn't usable yet);
3. writes the new bootstrap server and keys into `.env`;
4. starts the Flink statements (`03-orders`, `04-sales-per-minute`, `05-store-alerts`);
5. applies again with Tableflow on, now that `orders` exists.

If the Terraform state predates Terraform owning the cluster, `confluent-up` and `confluent-deploy` refuse to run, so they can't create a second cluster. Run the teardown first.

**Between demo runs** (story 9): `make demo-down` deletes the Flink statements and runs `make confluent-down`, which destroys everything except the environment and cluster. `make demo-up` brings it back. The cluster still bills while it's kept.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `make confluent-check` says the key "has no access" | The key can't see any organization, typically because it was made in the UI for a service account with no roles. Run `make confluent-key`. |
| `orders.raw` fails with 403 on the first `make confluent-up` | A binding hadn't taken effect yet. Run `make confluent-up` again: finished resources are skipped. |
| "More than one Kafka cluster" (`make demo-preflight`) | Set `CONFLUENT_CLUSTER_ID=lkc-…` in `.env`, or run the teardown to clear old clusters. |
| Deploy stops: "state is from before infra/confluent managed the environment and cluster" | Run `make confluent-destroy`, then `make confluent-deploy`. |
| A Flink statement fails with an authorization error (story 3) | The error names the missing resource. Add a binding to `locals.bindings` and run `make confluent-up`. |
