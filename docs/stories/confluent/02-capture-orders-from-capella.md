# Story 2: Capture orders from Capella

**Status:** Done (2026-12-15)
**Depends on:** [1 - Confluent Cloud environment](01-confluent-cloud-environment.md)
**Deck:** slide 18 (the "Connector" box), slide 19 (the "1 · Captured" column)

## Why
This is the bridge between the two acts. An order the store's Edge Server syncs into Capella must land in Kafka with no change to the POS. That's the line on slide 18: "Nobody changes the POS app."

## Decision: a fully managed connector (2026-12-15)

The spike's two options were (A) a custom connector, built by uploading the Couchbase plugin, and (B) Kafka Connect in Docker. Both were superseded by a third option: Confluent Cloud now offers a **fully managed Couchbase Source connector** ([docs](https://docs.confluent.io/cloud/current/connectors/cc-couchbase-db-source/cc-couchbase-db-source.html)). There's no plugin to upload, no Docker, and Confluent runs it. It's created by Terraform like everything else in story 1. For the deck, "fully managed" is now literally true.

**Networking:** it reaches Capella over the public internet, from Confluent's published egress IPs for connectors in AWS us-east-2. Capella allows only those addresses, not 0.0.0.0/0. Private networking would need a Dedicated or Enterprise cluster, which is out of scope for the demo.

## How it's built

Everything is in [infra/confluent/main.tf](../../../infra/confluent/main.tf), run with `make`:

| Piece | What | Why |
|---|---|---|
| `confluent_connector.couchbase_source` (`brewpos-orders-source`) | Class `CouchbaseSource`, bucket `brew`, collection `pos.orders` only, topic `orders.raw` | Captures from the system of record: no change to the POS or Edge Server. |
| `RawJsonSourceHandler` + `output.data.format = BSON` | The Kafka value is the order document's raw JSON bytes, and the key is its document ID | Story 3's Flink SQL parses the document itself. The BSON format uses a byte-array converter, which passes the bytes through untouched. |
| `couchbase.stream.from = SAVED_OFFSET_OR_NOW` | No history backfill. After a restart, it resumes from its saved offset. | The seeded history (August 2026) would distort sales per minute. A restart must not lose or repeat orders. |
| Runs with `brewpos-connector`'s Kafka key | It can create and write `orders.raw`, and nothing else | Least privilege, from story 1. |
| `data.confluent_ip_addresses.connect_egress` | Confluent's egress IPs for connectors in AWS us-east-2: 19 `/32` addresses on 2026-12-15 | They're what Capella has to allow. `make capella-connector-access` adds them. |
| `brewpos-observer` service account, plus `make confluent-tail` | Read-only on every BrewPOS topic. Its key goes in `.env` as `CONFLUENT_OBSERVER_*`. | The acceptance tests need to watch `orders.raw`, and no other key can read it except Flink's. |

The connector is created **only once** `CB_CONNECTOR_PASSWORD` is set in `.env` (Terraform `count`), so `make confluent-up` works before the Capella user exists.

## Steps

**Done on 2026-12-15:** steps 1–3 (19 IPs allowed, `kafka-connector` created, connector `lcc-yox3m9p` RUNNING), plus the simulator, update and restart checks. Also done: the Register-through-Edge-Server latency runs (3 orders) and the outage check. **All acceptance criteria are met.**

1. **Give the connector access to Capella:**
   ```bash
   make capella-connector-access
   ```
   With `CAPELLA_API_KEY` in `.env`, this does two things through the Capella Management API:
   - It adds Confluent's **19** connector egress IPs for AWS us-east-2 to the cluster's Allowed IP Addresses, with the comment `confluent-connect`.
   - It creates the database user `kafka-connector` with **Read on `brew.pos.orders` only**, and writes its generated password into `.env`.

   Without a key, it prints the same two steps for the Capella UI, with the IP list. To get a key: Capella > **Organization** > **API Keys** > **Generate Key**. Give it a role on the project that can manage cluster access, and allow your current IP on the key. The same key also enables `make sync-deploy`'s API upload.
2. *(merged into step 1)*
3. **Create the connector:**
   ```bash
   make confluent-up        # now also creates brewpos-orders-source
   make confluent-check     # Connector brewpos-orders-source RUNNING (tasks: RUNNING)
   ```
4. **Watch orders arrive:**
   ```bash
   make confluent-tail                                    # new records in orders.raw
   python scripts/simulate_traffic.py --store 20873 --interval 5   # second terminal
   ```
   Each line shows the store, status, total, and how many ms after the order's `updatedAt` it reached Kafka.
5. Run the acceptance checks below, and record the numbers in [measurements.md](measurements.md).

## Acceptance criteria
- [x] An order placed on the React Register (store 10492) appears in `orders.raw` **once the Edge Server has synced it to Capella**. Verified 2026-12-15 with 3 orders: Submit to topic **median 173 ms, worst 210 ms**. Measured with the millisecond submit time in the document ID against the Kafka timestamp (see measurements.md). Each order then produced exactly one event per status change.
- [x] An order from `simulate_traffic.py --store 20873` also appears. Verified 2026-12-15: 4 orders, each in `orders.raw` 0.2–1.5 s after its Capella write. The value is the raw JSON document, and the key is its document ID (`order::20873::20261216::1`).
- [x] **Outage check:** with the App Endpoint paused, orders placed in store 10492 do **not** appear. After resuming, they all appear, with `createdAt` times from during the outage. Verified 2026-12-15: 2 orders created at 02:43:00 and 02:44:22 during the pause. Nothing reached Kafka. Once Edge Server reconnected, both reached `orders.raw` at 02:55:21.320, 6 ms after Edge Server pushed them, with `createdAt` unchanged (10–12 minutes late). **Only their final state (COMPLETED) arrived.** See findings 6 and 7.
- [x] Updates (status changes such as PAID, then READY, then COMPLETED) produce additional events. Verified 2026-12-15 with `--auto-advance`. An order produced PAID, IN_PREPARATION (once per item started), READY and COMPLETED, **and every change arrived twice** with an identical body and the same `updatedAt`. So one simple order means about 8 events. See the findings below.
- [x] The connector restarts without losing or duplicating its position (`SAVED_OFFSET`). Verified 2026-12-15: paused it through the Connect API, wrote orders 5 and 6 while paused, and nothing arrived for 33 s. After the resume, both arrived within about 4 s, and the counter document's values continued 4 → 5 → 6 with no gap. Nothing was lost, and nothing was repeated beyond the known doubling.

## Findings for story 3 (2026-12-15)

1. **Changes written straight to Capella arrive twice; Register orders arrive once.**
   - **Simulator orders** (store 20873, written with the Python SDK): every change arrived twice, with an identical value and `updatedAt`, on consecutive offsets. App Services imports each SDK write by updating the document's hidden sync metadata (xattrs), and Capella's change stream reports that as a second change with the same body.
   - **Register orders** (store 10492, through Edge Server and App Services, which write the metadata in the same step): one event per change.
   - Story 3 must still deduplicate, for example on `(orderId, orderStatus, updatedAt)`, because store 20873's background traffic comes from the simulator.
2. **`pos.orders` also holds per-store, per-day counter documents** (`counter::<store>::<yyyymmdd>`) whose value is a bare number, not an object. Story 3 must drop them quietly (key prefix `counter::`, or a value that isn't a JSON object). They must not land in `orders.dlq`.
3. **Measuring latency precisely:** `updatedAt` and `createdAt` record whole seconds, so the tail's "ms after updatedAt" figure can be up to about 1 s off. Register order IDs carry the submit time to the millisecond (`order::10492::20261216T023712753Z::p9t8`). Use that against the Kafka timestamp for slide numbers.
4. **The trial allows fully managed connectors**: creation took 3 min 10 s, and no payment method was asked for.
5. **Capella's tier allows DCP**: the connector reached RUNNING and streamed.
6. **After an outage, only each order's latest state arrives.** Edge Server replicates the current revision of each document, not every intermediate one. So an order taken and completed during the outage reaches Capella, and Kafka, only as COMPLETED. **Counting only PAID events would miss every outage order.** Stories 3 and 4 must count the *first event seen per `orderId`*, whatever its status.
7. **Edge Server's retry backoff reaches 300 s.** While the App Endpoint is paused, Capella answers 503 ("DB is currently under maintenance"), and Edge Server retries with doubling delays: 128 s, 256 s, then 300 s. After a resume, the backlog can wait up to 5 minutes. In the demo, run `make online` right after resuming, which restarts replication at once (or use `make offline` / `make online` for the outage itself).

## How to test
```bash
make confluent-tail                         # FROM=beginning to replay, FULL=1 for whole documents
python scripts/simulate_traffic.py --store 20873 --interval 5
```

## Decision log
| Date | Decision | Evidence |
|---|---|---|
| 2026-12-15 | Fully managed `CouchbaseSource` connector, not a custom connector and not Docker Connect | Confluent docs: a managed Couchbase Source connector exists. It supports Capella over public egress IPs (allowlisted) or PrivateLink. Terraform provider 2.96 has `confluent_connector` and `confluent_ip_addresses`. |
| 2026-12-15 | Raw JSON value (`RawJsonSourceHandler` + `BSON`), key = document ID, stream from now | Story 3 parses in Flink. Backfilling the seed history would distort per-minute counts. |

## Risks and open questions
- **Capella allowlist:** add Confluent's connector egress IPs for AWS us-east-2 (printed by `make confluent-up`), not 0.0.0.0/0.
- ~~**Trial:**~~ Managed connectors work on the trial (2026-12-15).
- ~~**Capella tier and DCP:**~~ DCP works: the connector is RUNNING and streaming.
- **Cost:** fully managed connectors bill per task-hour plus throughput. Check with `make confluent-cost` the next day, and record the figures in measurements.md.
- ~~**Value format:**~~ Verified: `BSON` with the raw handler writes the document's JSON bytes unchanged.
- **The `channels` field and other sync metadata** come through in the raw document. That's fine: story 3 drops them.
- **Deletes and expiries:** decide whether they're needed. Probably not: orders aren't deleted in the demo.
