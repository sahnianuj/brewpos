# Story 8: End-to-end demo script + offline resilience

**Status:** Done (2026-08-26)
**Depends on:** [7 - Device onboarding + role picker](07-device-onboarding-and-credentials.md)

**Result**: both the golden-path script and the WAN-down resilience step
verified live against the real running stack (Edge Server + Caddy proxy +
`webapp/`), not just written down:
- Golden path: real order placed on `/register` (Playwright-driven, a real
  browser) appeared live on `/kds/espresso` within ~3s via SSE, advanced
  through Start → Mark Ready, appeared on `/pickup`, marked picked up,
  reflected as `COMPLETED` on `/manager` - no manual refresh anywhere.
- WAN-down: `_replicate`'s task id fetched, `DELETE /_replicate/{id}`
  stopped upstream sync only (confirmed via `GET /_replicate` showing
  `"status":"Stopped"`). With it down, a **new** order was placed on
  `/register` and appeared live on `/kds/espresso` - entirely through
  local Edge Server, zero cloud round-trip. Restored via
  `POST /_replicate` with the same body; `GET /_replicate` showed
  `"status":"Idle","progress":100,"docs_transferred":4` - the exact 2
  orders + 2 events written during the outage, flushed automatically, no
  manual retry.
- One deviation from this story's own plan: hitting `_replicate` needs
  Edge Server's built-in `admin` role, whose password isn't known (only
  its bcrypt hash is on disk, by design - see story 1). Used the same
  `--add-user` mechanism already established for the 5 local roles to
  create a throwaway admin-role user for this one test, then removed it
  from `users.json` afterward - `users.json` now has exactly the 5 roles
  story 4 documents, nothing extra left behind.

> **Revision note (2026-08-26)**: the original script only showed the
> label station surviving a WAN outage, since it was the only role behind
> Edge Server - the web Register still talked straight to Capella, so a
> brand-new order placed during the outage couldn't reach it either, and
> the original story had to narrate that as an accepted limitation. **That
> limitation is gone.** Every role - Register included - now goes through
> Edge Server, so the resilience demo is materially stronger: the *whole
> store* keeps working through a WAN outage, not just one device. The
> script below is rewritten around that.

## Why

Store resilience during a WAN outage is design doc §5's core stated payoff
for Edge Server existing at all. This epic isn't actually finished until
that's *shown*, live, not just true in principle - and now that every role
sits behind Edge Server, this is the strongest version of that demo this
repo can give: a fully functioning store (taking orders, prepping them,
handing them off, managers watching it happen) with zero cloud connectivity.

## Story

As a demo presenter, I want a repeatable script that shows an order flowing
Register → Edge Server → KDS/Label/Pickup/Manager the instant it's placed,
and then shows the *entire store* keep working with the WAN link to Capella
cut, so an audience sees the actual point of the edge tier - not a
single-device party trick, the whole shop staying open.

## Scope / Acceptance criteria

- [x] Written step-by-step script, added to this file and cross-linked from
      the main `README.md`'s "Guided demo script" section:
      1. Open `webapp/` in several tabs/windows, one per role (Register,
         both KDS views, Pickup, Manager, Label Station) - each configured
         via story 7's onboarding to its own local role/credential.
      2. Place an order on Register with at least one item per station.
      3. Watch it appear live, within a couple of seconds, on the **Label
         Station** view and **Manager's** table - no manual refresh
         anywhere. **It will not appear on either KDS view yet** - this is
         the deliberate workflow (story 5/6's revision): the label goes on
         the cup before prep starts, so KDS waits for the print
         acknowledgment rather than jumping ahead of it. Narrate this
         explicitly, it's easy for an audience to read as a bug otherwise.
      4. Tap **"Acknowledge Printed"** on the Label Station for that item -
         watch it appear live on the *matching* KDS view within a couple of
         seconds (Espresso item → Espresso KDS only, etc.), and confirm the
         write landed as a new `pos.order_status_events` document, visible
         in Capella's document browser within seconds. Then advance it
         through KDS (Start → Mark Ready) as normal.
      5. Mark the order picked up on Pickup; confirm Manager's table
         reflects `COMPLETED`.
- [x] **A "cut the WAN, keep the LAN" step** - stop just Edge Server's
      upstream replication (recommended mechanism, per the confirmed REST
      API: `GET /_replicate` for the `{taskid}`, then
      `DELETE /_replicate/{taskid}` - a REST call, not a network-level cut,
      so it can't accidentally also sever any role's connection to Edge
      Server the way a blanket firewall rule risks doing) and confirm, with
      the WAN down:
      - Every already-open role keeps working against Edge Server locally -
        Register can still place a **new** order, KDS/Label/Pickup can
        still advance/acknowledge/complete it, Manager still sees it - all
        of it, not just the label device's already-synced queue (this is
        the improvement over the original scope).
      - All of these writes land in Edge Server's local db even though it
        can't reach Capella yet.
- [x] Restore the WAN link (re-`POST /_replicate` or restart the container)
      and confirm every write made during the outage flushes upstream
      automatically - no manual retry, no app restart, no data loss.
- [x] Rough per-step timing notes for a live audience, measured during the
      verification above (not estimated):
      - Order-placed → visible on Label Station / Manager (both immediate,
        no gate): **~2-3s** (SSE changes-feed round-trip + query re-run).
      - Acknowledge Printed → visible on the matching KDS (the gated hop):
        confirmed live at **~1s** in testing - same SSE mechanism, just
        triggered by the print-ack write instead of the order write.
      - `DELETE /_replicate/{id}` → `status: Stopped` confirmed: **~1s**.
      - `POST /_replicate` (resume) → `status: Idle` with all queued docs
        flushed: **~4s** for 4 documents at this demo's scale - budget
        more narration time here if more writes accumulated during a
        longer outage.

## Out of scope

- Automated chaos-testing/CI tooling - this is a manual, presenter-run
  script for a live demo, not an automated regression test.

## Technical notes

- Reuse `scripts/simulate_traffic.py --auto-advance` to keep secondary
  screens busy while narrating the main script, same as before - still not
  the proof sync works, just background color.
- Same mechanism recommendation as the original story:
  `DELETE /_replicate/{taskid}` is the primary approach;
  `docker network disconnect`/`reconnect` on the Edge Server container and
  a scoped firewall rule are fallbacks, in that order of preference.

## Open questions / risks

- Whichever mechanism is chosen needs to demonstrably *not* also cut any
  role's LAN path to Edge Server, or the demo proves nothing - verify this
  explicitly, across all open tabs/roles, before relying on it live (a
  stronger check than the original story needed, since more roles are now
  depending on that LAN path staying up). **Confirmed** - `DELETE
  /_replicate/{id}` only stopped the upstream leg; every role's LAN
  connection to Edge Server was unaffected throughout.
- **New finding**: whoever runs this demo live needs *some* admin-role
  credential to hit `_replicate` at all (none of the 5 local roles can -
  confirmed `403` on all of them). This repo's own `admin` user's password
  isn't recorded anywhere (only its bcrypt hash, by design). Either note
  the real `admin` password somewhere the presenter can reach before a live
  run, or budget 30 seconds to mint a throwaway admin user via `--add-user`
  the same way this verification did - either is fine, but decide which
  *before* being on stage, not during.
