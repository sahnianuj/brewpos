# Story 7: Device onboarding + role picker

**Status:** Done (2026-08-26)
**Depends on:** [6 - Printed-acknowledgment write-back](06-printed-acknowledgment-writeback.md)
(functionally could be built right after story 5, but sequenced last of the
"core" stories so it isn't wasted effort if story 5/6 surface a change to
what config the app actually needs)

**Result**: `webapp/src/onboarding/Onboarding.jsx` + `webapp/src/edge/config.js`,
storing to `sessionStorage`, not `localStorage` as originally planned - a
correction made after actually trying to test the app: this demo is
commonly run from one laptop with several browser tabs standing in for
several physical devices, and `localStorage` is shared across every tab of
the same origin, so onboarding as Register in one tab silently configured
every other tab as Register too. `sessionStorage` is isolated per tab,
which is exactly the isolation multi-tab testing needs - tradeoff is a
closed tab forgets its config (a 5-second re-onboard). See below.

> **Revision note (2026-08-26)**: this was originally a Flutter
> `flutter_secure_storage` setup screen for one implicit role
> (`label-station`). It's now a **React onboarding screen with an explicit
> role picker across all six roles** (Register / KDS Espresso / KDS
> Warming / Pickup / Manager / Label Station), backed by browser
> `sessionStorage` instead of Android Keystore (see the Result line above
> for why `sessionStorage` specifically, not `localStorage`). The original
> story explicitly called out keeping the stored config's shape
> "forward-compatible with an eventual role field... without building the
> switch itself" - that switch is exactly what's being built now, since the
> unified app is multi-role from day one rather than deferring it.

## Why

Nothing in stories 7-8 should ship with any role's password compiled into
the app - and since one React build now serves all six roles, the app
needs to know *which* role a given device/browser tab is acting as before
it can pick the right route/nav/local credential.

## Story

As a demo builder setting up a device (or just a browser tab standing in
for one), I want to enter Edge Server's host/port, a device credential, and
pick a role once at first launch, so the same app build isn't hardcoded to
one Edge Server instance or one role, and doesn't ship a secret in the
bundle.

## Scope / Acceptance criteria

- [x] First-launch setup screen (`webapp/`, shown when no config is stored)
      captures: Edge Server host, port, username, password, and **role**
      (a select: Register / KDS Espresso / KDS Warming / Pickup / Manager /
      Label Station). Pre-fill host/port with sensible local-dev defaults
      (Edge Server's confirmed default port `59840` behind the CORS
      proxy's HTTPS port `8443` - see story 1's revision note for why
      HTTPS, not plain HTTP) as editable fields, not blank.
- [x] Stored via `sessionStorage`, keyed so a reset clears it cleanly - not
      `localStorage`; see the Result note above for the multi-tab reason
      that correction happened. Still explicitly **weaker** than
      `flutter_secure_storage`'s Android Keystore backing (the original
      story's requirement) - credentials are visible in browser storage,
      same accepted demo-scale tradeoff the old browser app already took
      for its own shared Capella credential ("credentials visible in page
      source - fine for this demo, not a pattern for a real deployment").
- [x] Role selection determines: which route the app lands on after setup,
      what the nav shows (a Register device shouldn't see a Manager link),
      and which stored credential is used for every `webapp/src/edge/`
      call - **not** a client-side-only cosmetic switch; the actual RBAC
      enforcement is still Edge Server's `access` map (story 4), this just
      means the UI doesn't offer actions the stored credential can't
      perform anyway.
- [x] A reset/reconfigure path exists in-app - no clearing browser storage
      by hand required to point the same build at a different Edge Server,
      credential, or role.
- [x] Every `webapp/src/edge/` call (story 5's `client.js`, `query.js`,
      `writes.js`) reads its base URL/credential from this stored config,
      not any hardcoded value used to get stories 7-8 working during
      development.
- [x] Manual test: clear the stored config, reload, confirm the setup
      screen reappears and re-entering the same values (including role)
      reconnects successfully and lands on the right view.

## Out of scope

- QR-code or other bulk-provisioning onboarding - manual entry is enough
  for a demo with a handful of roles/tabs.
- Any server-side device registry - Edge Server's own `users.json` (story
  4) is still the only source of truth for which credentials are valid;
  this story is purely about where the *client* remembers which one to use.

## Technical notes

- Keep this behind the same `edge/client.js` wrapper story 5 already
  isolates config-reading in, so swapping the config source later (e.g. a
  real device-management backend, if this ever goes past demo scale) is a
  small, contained change.

## Open questions / risks

- None significant - standard settings-screen work once story 5's client
  wrapper exists to plug into.
