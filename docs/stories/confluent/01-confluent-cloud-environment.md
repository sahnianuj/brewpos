# Story 1: Confluent Cloud environment

**Status:** Done (2026-12-15), apart from one manual follow-up (see [Follow-ups](#follow-ups))
**Depends on:** nothing
**Deck:** slide 18 (the "Confluent Cloud, fully managed" box)

## Why
Everything in Act 2 runs here. This story sets up a clean, private, documented environment with the least privilege needed, so later stories only add topics and statements.

## What this story delivers
- An environment with Schema Registry.
- One Standard Kafka cluster on AWS us-east-2, next to Capella.
- One Flink compute pool in the same region.
- Three service accounts, each with only the access it needs:
  - `brewpos-connector`: write `orders.raw`.
  - `brewpos-flink`: read `orders.raw`; write `orders`, `orders.dlq`, `sales_per_store_minute` and `store_alerts`.
  - `brewpos-hq-bridge`: **read only** on `orders`, `sales_per_store_minute` and `store_alerts`, plus its consumer group `hq-bridge`.
- API keys for those accounts, and the `orders.raw` topic.

## How provisioning works: Terraform, driven by `make`

Everything after the cluster itself is provisioned by **Terraform**, and you run it through **`make`**. You don't run `terraform` or the Confluent CLI by hand.

**Why Terraform and not CLI commands:**
- **Repeatable.** One command builds the whole environment. The original plan had about 40 CLI commands to paste, and any one could be mistyped.
- **Easy to review.** Every account and grant is written in one file, [infra/confluent/main.tf](../../../infra/confluent/main.tf), so least privilege can be checked by reading it.
- **Clean teardown.** `make confluent-down` removes exactly what was created, which story 9 needs.

**Prerequisites:** `terraform` (version 1.10 or later) and `python3` on your PATH. That's all: the helper script uses only the Python standard library, and `make confluent-key` installs the Confluent CLI if it's missing.

### The commands

| Command | What it does | Runs behind the scenes |
|---|---|---|
| `make confluent-key` | Run once. Opens a browser login, then creates a Cloud API key owned by your user and writes it into `.env`. | Installs the Confluent CLI into `.tools/bin` if needed (no Homebrew or Xcode), then `confluent login` and `confluent api-key create --resource cloud`. |
| `make confluent-check` | Proves the key works. Lists every environment with its clusters, Schema Registry and Flink pools. | Read-only calls to the Confluent Cloud REST API. |
| `make confluent-cost` | Daily cost per resource for the last 7 days, and the trial credit applied. | Read-only call to the Confluent Billing API. |
| `make confluent-plan` | Previews what Terraform would change. Creates nothing. | `terraform init` (first time only), then `terraform plan`. |
| `make confluent-up` | Creates everything, then writes the HQ bridge's connection details into `.env`. | `terraform apply`, then `terraform output`, copied into `.env`. |
| `make confluent-down` | Removes everything `confluent-up` created, and blanks those values in `.env`. | `terraform destroy`. |

All five run [scripts/confluent.py](../../../scripts/confluent.py), which:
- reads `CONFLUENT_CLOUD_API_KEY` / `_SECRET` from `.env` and hands them to Terraform,
- finds the environment and cluster IDs through the API, so you never copy them into `.env`,
- never prints a secret.

[infra/confluent/README.md](../../../infra/confluent/README.md) explains every resource, every role binding and why each exists.

### What is manual, and what isn't

| Done by hand, once | Done by `make` and Terraform |
|---|---|
| Sign up for the trial | Flink compute pool `brewpos-pool` |
| Create the Kafka cluster (UI) | 3 service accounts |
| Turn on Schema Registry (automatic with the first cluster) | 39 least-privilege role bindings |
| Run `make confluent-key` (one browser login) | 3 API keys, with secrets in `.env` or Terraform state |
| | Topic `orders.raw` (6 partitions) |

The environment, cluster and Schema Registry were first **read** by Terraform, never managed. Since 2026-12-15 Terraform creates them too, so `make confluent-destroy` / `make confluent-deploy` can rebuild everything from nothing (see [infra/confluent/README.md](../../../infra/confluent/README.md#destroy-and-fresh-deploy)). `make confluent-down` still keeps them.

## Steps to reproduce from scratch

1. **Sign up and create the cluster (UI).** Create a Standard cluster on AWS us-east-2, the same cloud and region as Capella.
2. **Check Schema Registry (UI).** On the environment page, the right-hand panel should show a **Stream Governance package** (Essentials is enough). If none is shown, click **Enable**.
3. **Get a Cloud API key:**
   ```bash
   make confluent-key
   ```
   Why not create the key in the UI? A key made there for a service account has no roles and can see nothing. On 2026-12-15 the first such key returned empty lists for every organization, environment and service account. A key can't grant access to itself, so getting the first working key always takes one human login.
4. **Confirm connectivity:**
   ```bash
   make confluent-check
   ```
   A 401 means the key or secret is wrong. "Has no access" means rerun `make confluent-key`.
5. **Provision:**
   ```bash
   make confluent-plan     # optional preview: "45 to add, 0 to change, 0 to destroy" on a fresh environment
   make confluent-up       # type "yes"; takes about 5–8 minutes
   ```
   The slow part is the role bindings. After creating each one, the provider waits about 40–90 seconds until it has taken effect, so that creating `orders.raw` straight afterwards doesn't fail with a 403. If it fails anyway, run `make confluent-up` again: finished resources are skipped.
6. **Verify:**
   ```bash
   make confluent-check    # now also lists brewpos-pool
   ```
   Then check that `git status` shows no `.env`, no `*.tfstate` and no `.tools/`.

## What `.env` holds afterwards

| Variable | Written by | Used by |
|---|---|---|
| `CONFLUENT_CLOUD_API_KEY` / `_SECRET` | `make confluent-key` | Terraform, through `make` |
| `CONFLUENT_BOOTSTRAP` | `make confluent-up` | HQ bridge (story 7) |
| `CONFLUENT_HQ_KEY` / `_SECRET` | `make confluent-up` | HQ bridge |
| `SCHEMA_REGISTRY_URL` / `_KEY` / `_SECRET` | `make confluent-up` | HQ bridge |

The connector's key isn't in `.env`. It stays in Terraform state, where story 2 uses it to create the connector. Terraform state (`infra/confluent/terraform.tfstate`) holds every secret it created. It's git-ignored: never share it.

## Resources created

| Resource | Value | Notes |
|---|---|---|
| Environment | `default` (`env-z9p700`) | Kept the default name: Terraform only reads it. |
| Kafka cluster | `brewPOS-demo` (`lkc-pg35mw2`) | Standard, AWS `us-east-2` (Ohio), internet networking, 1 eCKU minimum, 99.9% SLA. Bootstrap: `lkc-pg35mw2.us-east-2.aws.public.confluent.cloud:9092`. Created 2026-12-15 in the UI. |
| Schema Registry | `lsrc-38m31v2` | Essentials, **GCP `us-east1`**. See the note below. |
| Flink compute pool | `brewpos-pool` (`lfcp-do38opo`) | AWS `us-east-2`, max 5 CFU. Terraform. |
| `brewpos-connector` | `sa-gk82z7v` | Kafka key `IO5KUZVNRCA5PB6O`, secret in Terraform state. |
| `brewpos-flink` | `sa-q8xqgnd` | No key: statements run as this account. |
| `brewpos-hq-bridge` | `sa-pkvoq32` | Kafka key `ZIQOGWJF7XLF7RXD`, Schema Registry key `V3RZYT7SPAE7RANJ`, secrets in `.env`. |
| Topic `orders.raw` | 6 partitions, default 7-day retention | Created with the connector's own key, which proves that key and its bindings work. |

Key IDs aren't secrets; their secrets are.

**Why Standard on AWS us-east-2:** the Capella cluster is in AWS US East (Ohio), so this keeps Kafka in the same cloud and region. The connector's traffic stays local, with no cross-cloud egress and no added latency in the measured numbers. Checked on 2026-12-15 against Confluent's [regions and availability page](https://docs.confluent.io/cloud/current/clusters/regions.html): AWS us-east-2 supports Custom Connectors, Flink, Tableflow and Schema Registry. Standard supports custom connectors, Tableflow and role-based access on topics, and it's the cheapest type with an uptime SLA.

**Schema Registry is on GCP, not AWS.** Confluent creates one Schema Registry per environment, in the region of the first cluster, and it can't be moved. A first cluster was created on GCP us-east1 (`lkc-zm9y5o0`) before Capella's region was known, and deleted the same day. Only schema lookups cross clouds, and clients cache schemas after the first lookup, so Kafka traffic is unaffected and the cost and latency are negligible. Moving it would mean a new environment and a new cluster. Not worth it for this demo; mention it if anyone asks about the architecture.

## Acceptance criteria
- [x] The cluster, Schema Registry and compute pool all show as running, and their IDs are recorded above.
- [x] `make confluent-check` connects and lists the cluster, Schema Registry and `brewpos-pool`.
- [x] `make confluent-up` completes, and `orders.raw` exists. It was created with the connector's own key, which proves that key works.
- [x] `.env.example` lists the new variables, and `git status` shows no secrets.
- [x] The least-privilege test of the HQ key (it can't read or write `orders.raw`, but can read `orders`). 2026-12-16, on the redeployed cluster: reading `orders` works; reading `orders.raw` and writing `orders` both fail with `TOPIC_AUTHORIZATION_FAILED`.

## Follow-ups
- [ ] **Trial credit and expiry:** the hourly rate is already recorded in [measurements.md](measurements.md) ($0.75 per eCKU-hour, from `make confluent-cost`). The credit amount and expiry date aren't in Confluent's API, so read them in the UI: top-right menu (☰) > **Billing & payment** > **Payment details & contacts**, the promotional credits section. Add them to `measurements.md`, and set a reminder for 3 days before the expiry date.
- [x] **Delete the auto-created Flink pool** `lfcp-7y7ojdj` (max 10 CFU). Deleted in the UI on 2026-12-15; `make confluent-check` now lists only `brewpos-pool`.

## Cost and limits
- The cluster bills by the hour from creation, whether or not data flows: Standard has a minimum of 1 eCKU.
- The Flink pool bills only while statements run. Schema Registry Essentials is free up to its schema limit.
- Service accounts, role bindings and API keys are free.
- Teardown: `make confluent-destroy` deletes everything, cluster included; `make confluent-deploy` rebuilds it (story 9).

## Open questions
- ~~Is the custom connector available on this cloud and region?~~ Yes: AWS us-east-2, on Standard clusters.
- ~~Is Tableflow available on Standard?~~ Yes, on all cluster types in AWS us-east-2.
- Does the **trial** itself enable custom connectors and Tableflow, or do they need a payment method on file? Find out in story 2 and story 6 respectively.
