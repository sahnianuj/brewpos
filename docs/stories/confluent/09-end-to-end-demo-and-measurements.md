# Story 9: End-to-end demo, measurements and teardown

**Status:** Done (2026-12-16)
**Depends on:** stories 1–8
**Deck:** slide 21 (the script), slide 22 (the numbers), slide 20 (replaces the illustrative chart if the run is clean)

## Why
A panel remembers one smooth demo, not eight working parts. This story turns the parts into one repeatable run that tells Act 1 and Act 2 as a single story, measures what the deck claims, and leaves a recording to fall back on.

## Scope
1. **Screen layout** (`docs/demo-layout.md`):
   - Left half: the Act 1 store windows (Register, Espresso Bar, Label Station, Pickup).
   - Right half: the Head Office view.
   - Second desktop: the Confluent Cloud UI (`orders` message viewer, Flink workspace, Schema Registry) and Capella (App Endpoint pause and resume).
2. **Pre-flight script** (`scripts/demo_preflight.sh`) checks:
   - Edge Server is up and replication is idle.
   - The connector is running.
   - All Flink statements are running.
   - The bridge is healthy.
   - Store 20873 traffic is flowing.
   - The Tableflow table is fresh.
3. **Run script** (`docs/demo-script-act2.md`): the three moments from slide 21, with what to click, what to say, and the line for each leader. It follows straight on from Act 1's moment 3, so it's one link cut, seen from both sides.
4. **Measurements** (`docs/stories/confluent/measurements.md`): 3 clean runs. Record the median and worst for each:
   - Register to `orders.raw`; Register to `orders`; Register to the Head Office ticker
   - Link cut to the QUIET alert
   - Link back to BACK, and to all outage orders counted in the right minute
   - Order in `orders` to the Iceberg table
   - Outage orders counted correctly, as [n] of [n]
   - Then fill in the purple brackets on deck slide 22 from these. Replace the slide 20 chart's illustrative data with the outage-run CSV, and relabel it "measured".
5. **Recording:** one clean 5-minute screen recording of both acts, as the fallback. Save it next to the Act 1 recording, and reference it in the slide 21 notes.
6. **Teardown and cost** (`scripts/confluent_down.sh`):
   - Pause or delete the Flink statements, the compute pool, the connector and Tableflow.
   - Keep the topics and schemas only if the cluster type costs nothing idle.
   - Record the credits used in `measurements.md`.
   - A matching `confluent_up.sh` brings everything back for the panel day. Time it.

## What was built (2026-12-15)
- **Screen layout and run script:** one file, [docs/demo-script-act2.md](../../demo-script-act2.md), rather than two (`demo-layout.md` would have been one table). It covers the layout, the before-the-panel timeline, the three moments with what to do, show and say for each leader, recovery steps, and the afterwards commands. Bracketed values are filled in from the outage run.
- **Pre-flight:** `make demo-preflight` ([scripts/demo_preflight.py](../../../scripts/demo_preflight.py)), not a shell script, so it reuses the existing Python helpers. It checks Edge Server replication, the connector (RUNNING, tasks RUNNING), the three Flink statements, the bridge (consuming, lag), store 20873's last order (2 minutes at most), and how far the Iceberg table is behind the live stream (10 minutes at most). Its first run correctly failed only on "20873 traffic", because the simulator wasn't running.
- **Slide 20 data:** `make outage-csv` ([scripts/outage_csv.py](../../../scripts/outage_csv.py)) writes `measurements/outage-run-<date>-<store>.csv`: orders per minute by when made and by when arrived, zeros included.
- **Teardown and restore:** `make demo-down` deletes the Flink statements first (they run as `brewpos-flink`, which Terraform then deletes), then runs `confluent-down`: pool, connector, Tableflow, keys, service accounts and `orders.raw`. `make demo-up` reverses it: `confluent-up`, then the statements for stories 3–5. Flink tables are `CREATE TABLE IF NOT EXISTS`, and `orders.raw` comes back empty, so a restore doesn't replay old orders. **Not run yet**, because it tears down the live demo. Run and time it once the outage run is recorded.
- **The cluster isn't touched by either.** It bills $0.75 an hour while it exists; after the panel, `make confluent-destroy` deletes it with everything else (`make confluent-deploy` rebuilds it all).

## Acceptance criteria
Done means the tooling is built and confirmed working. Rehearsals, the recording and the deck numbers are panel prep (below).

- [x] `make demo-preflight` checks the whole pipeline and names what's wrong: on 2026-12-16 it failed only on stopped 20873 traffic, then said READY once the simulator ran.
- [x] The run script exists: [docs/demo-script-act2.md](../../demo-script-act2.md).
- [x] `make outage-csv` exports the slide 20 data (`measurements/outage-run-2026-12-16-10492.csv`).
- [x] `make confluent-destroy` deletes everything in Confluent Cloud except the Cloud API key (ran 2026-12-16). The empty `default` environment and its Schema Registry stay, because Confluent won't delete an organization's last environment.
- [x] `make confluent-deploy` builds a working demo from nothing: `make demo-preflight` says READY afterwards. 2026-12-16, after `make confluent-destroy`: all eight checks OK on the new cluster (`make hq-destroy`, then `make hq` to pick up the new keys).

## Panel prep (not part of done)
- Two dry runs of Act 1 + Act 2, each under 20 minutes. Moment 2 runs `make online` in a terminal, so keep one open.
- Measured numbers for slide 22 (3 runs, median and worst) in `measurements.md`; slide 20 chart from a 10+ minute outage CSV, relabelled "measured".
- A 5-minute fallback recording that plays from the deck machine.
- The day after the final `make confluent-destroy`, check the billing page shows no new charges.
- The run time `make confluent-deploy` prints, so you know how early to start it.

## Panel-day checklist
- Run `make confluent-deploy` the evening before (then `make hq`), and `make demo-preflight` 1 hour before.
- Check that Capella is awake (free-tier cold starts), and that the laptop's IP is in the Capella allowlist (new network?).
- Recording open in a tab. Phone hotspot ready as a network fallback.
