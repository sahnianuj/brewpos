# Brew POS - React app

The live POS app: Register, KDS (Espresso/Warming), Pickup, Manager, and
Label Station, all as one React SPA. Every role talks to **Edge Server**
over plain REST + Server-Sent Events - there's no Couchbase Lite in the
browser (Couchbase Lite for JavaScript can't connect to Edge Server at
all - see `docs/edge-server-design.md` §3). See
`docs/stories/edge-demo-release/05-react-app-and-edge-server-client.md`
for the story this implements, and its README for the epic overview.

## Prerequisites

Edge Server and its CORS/HTTPS proxy need to be running first:

```bash
cd ../edge-server
docker compose up -d
```

This starts two containers: `edge-server` itself (port `59840`, plain
HTTP, not reachable from a browser directly) and `cors-proxy` (a Caddy
sidecar, port `8443`, HTTPS) - the app talks to the proxy, never to
`59840` directly. See `../edge-server/README.md`'s "CORS: Edge Server has
none" section for why both the proxy and HTTPS specifically are needed
(short version: no CORS support at all, and HTTP/1.1's 6-connection
ceiling gets exhausted once several roles are open as tabs - HTTPS is
what unlocks HTTP/2, which removes that ceiling).

## Running it

```bash
npm install     # first time only
npm run dev     # http://localhost:5173
```

Other scripts: `npm run build` (production build to `dist/`), `npm run
preview` (serve that build locally), `npm run lint` (oxlint).

**First time on this machine**: the proxy's certificate is self-signed
and browsers won't trust it automatically. Either visit
`chrome://flags/#allow-insecure-localhost`, enable it, and relaunch the
browser (trusts self-signed localhost certs permanently - least friction
for repeated runs), or open `https://localhost:8443` directly once and
click through the "not secure" warning (Advanced -> Proceed) - works,
just re-prompts each session.

## First launch: device setup

On first load (per browser tab - see "sessionStorage" below), a setup
screen asks for Edge Server's host/port, a device credential, and this
tab's **role**. Demo credentials, from `../edge-server/etc/users.json`:

| Role | Username | Password |
|---|---|---|
| Register | `register-1` | `Register2026!` |
| KDS - Espresso Bar | `kds-1` | `Kds2026!` |
| KDS - Warming Station | `kds-1` | `Kds2026!` |
| Pickup Board | `pickup-1` | `Pickup2026!` |
| Manager Dashboard | `manager-1` | `Manager2026!` |
| Label Station | `label-1` | `LabelStation2026!` |

Host/port default to `localhost` / `8443`.

**Testing multiple roles from one laptop**: open a **new** tab (not
"Duplicate Tab" - that clones the tab's session) per role. Config is
stored in `sessionStorage`, not `localStorage`, specifically so each tab
can be a different simulated device - see
`docs/stories/edge-demo-release/07-device-onboarding-and-credentials.md`'s
Result note. A closed tab forgets its setup; reopening means going
through the form again.

## Project layout

```
src/
├── edge/            Edge Server REST+SSE client - no Couchbase Lite
│   ├── client.js       base URL, Basic-auth header, keyspace helper
│   ├── config.js       device config (sessionStorage) + the 6-role list
│   ├── query.js        runQuery() + useLiveQuery() (SSE-driven)
│   ├── writes.js       getDoc/createDoc/saveDoc/deleteDoc, decrementStock
│   ├── ids.js           client-generated document ids (pure functions,
│   └── orderLogic.js    order-lifecycle logic - see their file headers)
├── onboarding/
│   └── Onboarding.jsx  first-launch setup screen
├── views/
│   ├── Register.jsx    menu browse -> customize -> cart -> submit
│   ├── Kds.jsx          shared by both stations (station passed as a prop)
│   ├── Pickup.jsx       READY board, mark picked up
│   ├── Manager.jsx      read-only stats + orders table
│   └── Label.jsx        live label queue, Simulate Print, Acknowledge Printed
├── App.jsx           gates on onboarding, renders the current role's view
│                      (no router - one tab = one role for its whole session)
├── utils.js          money()/timeAgo()/statusLabel() + STORE_ID
└── index.css          shared styling (Starbucks-green palette)
```

## Known gotchas

- **`SELECT alias.* FROM _ AS alias` nests the result under the alias
  key** (confirmed empirically, not just for UNNEST projections - see any
  view's query comments) - every query in `src/views/*.jsx` lists fields
  explicitly instead. If you add a new query and get back `{m: {...}}`
  instead of a flat row, this is why.
- **Bind parameters go in a `"params"` body key**, not `"args"` or
  `"parameters"` - both of those 400.
- **`useLiveQuery` reconnects if its SSE stream drops** (idle timeout,
  network blip, Edge Server restarting) - it has to handle this itself:
  the native browser `EventSource` API auto-reconnects for free, but it
  can't send the `Authorization` header Edge Server requires, so
  `src/edge/query.js` hand-rolls the SSE parsing over `fetch()` instead,
  which does *not* auto-reconnect unless told to. First version of this
  didn't handle a drop after the stream was already established - only a
  failed initial connection - so a view could silently stop receiving
  updates until manually reloaded. Fixed: `fetchEventStream()` now reports
  a drop distinctly from an intentional close, and `useLiveQuery`
  reconnects and re-syncs (a query re-run, to catch anything missed in the
  gap) when that happens. Verified by hard-restarting the `edge-server`
  container mid-session and confirming an already-open view recovers
  without a reload.
- **Vite's HMR has been unreliable a couple of times** while iterating on
  this app - stale module state after an edit that should have taken
  effect. If something looks wrong after a code change and you're sure
  the fix is right, do a hard restart (`Ctrl+C`, or
  `lsof -ti:5173 | xargs kill`, then `npm run dev` again) before assuming
  the code is broken.
- **This Edge Server instance is scoped to store `10492` only** - there's
  no store-switcher in Register because switching stores wouldn't
  actually sync through this Edge Server.
