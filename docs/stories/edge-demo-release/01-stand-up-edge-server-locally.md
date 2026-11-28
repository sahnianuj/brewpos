# Story 1: Stand up Edge Server locally

**Status:** Done (2026-08-25)
**Depends on:** nothing - first story

**Result**: `edge-server/` - `couchbase/edge-server:latest` via Docker
Compose, confirmed running as server version **1.1.0** (via the live
`Server` response header - matches this doc's research baseline exactly).
Both verification `curl`s passed (401 unauthenticated, 200 with the
bootstrap `admin` credential). See
[edge-server/README.md](../../../edge-server/README.md) for exact commands
and one real gotcha hit along the way: the `users.json` file format
assumed in earlier drafts of story 4 (a Sync-Gateway-shaped `{"roles":
{...}, "users": {...}}` wrapper) is **wrong** - confirmed by Edge Server
refusing to start with it. The real format is flat (top-level key = a
username directly); story 4 needs re-verifying against this before it's
implemented.

> **Revision note (2026-08-26)**: the epic's direction changed - Edge
> Server now sits behind a full React POS app (all roles), not one native
> label device, and the data model collapsed to a single scope (`pos` - see
> story 2's revision note). Two things changed in *this* story as a direct
> result, both purely additive to what's below:
> 1. `edge-server/docker-compose.yml` gained a second service, `cors-proxy`
>    (a `caddy:2` sidecar, HTTPS on port 8443) - Edge Server itself sends no
>    `Access-Control-Allow-Origin` header and has no CORS config key at all
>    (confirmed live, no doc gap), which only became load-bearing once the
>    client became a browser. See `edge-server/Caddyfile` - zero app logic,
>    just CORS headers + `OPTIONS` handling, forwarding everything else
>    (including the client's own `Authorization` header) straight through.
>    **Revised again the same day**: started on plain HTTP/8080, moved to
>    HTTPS/8443 (`tls internal { on_demand }`) once testing `webapp/` with
>    several roles open as tabs hit HTTP/1.1's 6-connections-per-origin
>    ceiling for real (SSE connections held open per live view exhausted
>    it, hanging even plain writes) - HTTP/2 removes the ceiling but only
>    negotiates over TLS. See `edge-server/README.md`'s CORS section for
>    the full story, including the `on_demand` gotcha.
> 2. Nothing else here changed - the bootstrap `admin` user, the
>    Docker-vs-native decision, and every finding below are still exactly
>    as confirmed.

## Why

Every later story needs a running Edge Server to configure against. This
story is deliberately just "it runs and answers" - no schema beyond the
bare default database, no replication, no auth beyond one bootstrap user
used purely to prove the REST API enforces auth at all. Stories 2-4 add to
the exact same config file incrementally; this story establishes its
skeleton.

## What's getting installed, from where (confirmed against the live docs, Aug 2026)

- **Product**: Couchbase Edge Server, current release **1.1.0** (the
  baseline `docs/edge-server-design.md` was researched against).
- **Two install paths exist. This story uses Docker as the primary path**
  (identical steps on macOS and Linux, no OS-specific package format to
  pick between) **and documents the native path as an alternative**
  (closer to what a real store box would run, but three different package
  formats depending on OS/distro):

  | Path | Image/package | Source |
  |---|---|---|
  | **Docker (recommended for this story)** | `couchbase/edge-server:latest` (~98 MB image) | [Docker Hub](https://hub.docker.com/r/couchbase/edge-server) |
  | Native - macOS | `couchbase-edge-server-1.1.0-macos.zip` | [couchbase.com/downloads?family=edge-server](https://www.couchbase.com/downloads/?family=edge-server) (page is bot-gated - open it in a real browser, the exact filename couldn't be scraped programmatically; confirm the version number shown matches 1.1.0+ before downloading) |
  | Native - Ubuntu/Debian | `couchbase-edge-server_1.1.0_amd64.deb` | same downloads page |
  | Native - Fedora | `couchbase-edge-server-1.1.0-x86_64.rpm` | same downloads page |

  Supported OS/arch for either path, per
  [Prerequisites](https://docs.couchbase.com/couchbase-edge-server/current/get-started/prereqs.html):
  macOS 13+ (Intel/ARM64), Ubuntu 22.04+ (x86_64 and ARM64), Debian 11+
  (x86_64), Fedora F40+ (x86_64).

## Scope / Acceptance criteria

### Docker path (primary)

- [x] Repo layout created:
  ```
  edge-server/
  ├── docker-compose.yml
  ├── etc/
  │   ├── config.json       # gitignored - see below
  │   └── users.json        # gitignored - created by --add-user, has a password hash in it
  └── databases/            # gitignored - holds store.cblite2, generated at runtime
  ```
  Add `edge-server/etc/config.json`, `edge-server/etc/users.json`, and
  `edge-server/databases/` to `.gitignore` (mirroring how `.env` is
  already gitignored in this repo) - `config.json` will hold real
  credentials once story 3 adds a `replications` entry, and `users.json`
  always holds a password hash. Commit a `edge-server/etc/config.example.json`
  instead, for reference.
- [x] `edge-server/docker-compose.yml`:
  ```yaml
  services:
    edge-server:
      image: couchbase/edge-server:latest
      ports:
        - "59840:59840"
      volumes:
        - ./etc:/opt/couchbase-edge-server/etc
        - ./databases:/opt/couchbase-edge-server/var/databases
  ```
- [x] `edge-server/etc/config.json` - minimal, matching the confirmed
  [config schema](https://packages.couchbase.com/couchbase-edge-server/config_schema.json)
  (paths below are **container-side** paths, per the volume mounts above):
  ```json5
  {
    interface: "0.0.0.0:59840",
    users: "/opt/couchbase-edge-server/etc/users.json",
    databases: {
      store: {
        path: "/opt/couchbase-edge-server/var/databases/store.cblite2",
        create: true
      }
    }
  }
  ```
  Deliberately minimal: no `collections` (story 2), no `replications`
  (story 3), no `enable_client_sync` (story 4) - each gets added by the
  story that actually needs it, not guessed at here.
- [x] `docker compose up -d` starts the container; `docker compose logs -f`
  shows it listening on `59840` with no errors.
- [x] Create one bootstrap user, purely to prove auth enforcement works -
  **not** the `label-1` device credential (that's story 4):
  ```bash
  docker compose exec edge-server couchbase-edge-server --add-user --create \
    /opt/couchbase-edge-server/etc/users.json admin --role admin --password '<password>'
  ```
  (`--password` used instead of the interactive double-prompt, for a
  scripted/reproducible run - fine for a throwaway local demo credential,
  not something to do with a real one.) This is the CLI's only two
  built-in roles (`admin` = full REST access, `replicate` = replication
  only) - it cannot grant the custom `collection_access`/`admin_channels`
  role story 4 needs; that role has to be hand-authored into `users.json`
  directly, which is why this bootstrap user is explicitly disposable, not
  the one any real device will use.

  **Confirmed result** - the CLI wrote this (bcrypt hash, not plaintext;
  note the field is `roles`, a plain array - **not** `admin_roles`, which
  an earlier draft of story 4 incorrectly assumed):
  ```json5
  // Couchbase Edge Server users file
  {
      "admin": {"password":"$2a$12$hcle0zxWNgGBGZQmInyXneeDjyOZ4yhLfi0rCS/nQJ1ERQBvMaHQ2","roles":["admin"]}
  }
  ```
  This also means the **top-level structure of `users.json` is flat** -
  every top-level key is a username directly. A first attempt at this file
  (before running `--add-user`) guessed a Sync-Gateway-shaped `{"roles":
  {...}, "users": {...}}` wrapper, and Edge Server refused to start:
  `ERROR: (Server) Failed to start server: Missing 'password' for user
  'roles'` - it was parsing the literal key `"roles"` as a username. Fixed
  by starting from `{}` and letting `--add-user` write the real shape.
  Whether a *named custom role* (distinct from a flat per-user grant) is
  expressible at all, and where, is unresolved - that's squarely story 4's
  job now, not guessed further here.
- [x] Restarted (`docker compose restart edge-server`) after both the
  `users.json` fix and after adding the `admin` user - unconfirmed whether
  a live reload exists; restart is what was actually verified to work.
- [x] **Verify auth is actually enforced** (not just "server responds") - confirmed: 401 without credentials, 200 with them:
  ```bash
  curl -i http://localhost:59840/store/          # expect 401 Unauthorized
  curl -i -u admin:<password> http://localhost:59840/store/   # expect 200, database info JSON
  ```
  Both outcomes matter - a 401 on the first proves `enable_anonymous_users`
  is correctly off by default (per design doc §1), not that the server is
  broken.

### Native path (alternative - not exercised this pass)

**Not used** - Docker was chosen and verified working end to end (see
above), so the native path below is documented for reference/future need
but was not itself tried on this machine. Flagging that plainly rather
than implying both were tested.

- [ ] Same `config.json`/`users.json` shape as above, but with **host**
  paths instead of container paths (e.g. `./edge-server/databases/store.cblite2`),
  and started directly:
  ```bash
  ./couchbase-edge-server /path/to/edge-server/etc/config.json
  ```
  On Linux, package-manager installs (`apt`/`dnf`) may register and start
  a system service automatically post-install - check
  `systemctl status couchbase-edge-server` before assuming you need to
  invoke the binary by hand.
- [ ] User creation and the two `curl` checks above are identical either
  way - only the process supervision differs.

### Either path

- [x] `edge-server/README.md` written documenting the exact commands used,
  how to stop/restart it (`docker compose down` / `docker compose up -d`),
  and the `users.json` format finding above - repeatable by someone else,
  not just true once here.

## Out of scope

- TLS/mTLS on the listener - plain HTTP is fine for a local dev demo; note
  in the doc that this is a demo-only shortcut, not a production posture.
  (`https.tls_cert_path`/`tls_key_path` exist in the schema if this changes
  later.)
- Anything involving `collections`, `replications`, or `enable_client_sync`
  in the config beyond the bare minimum to boot - those are stories 2-4.
- The custom `label-station` role/credential - story 4. The `admin` user
  created here exists only to prove auth works, and should not be reused
  as any device's actual credential.

## Technical notes

- **Confirmed config schema fields** relevant to this story (source:
  [config_schema.json](https://packages.couchbase.com/couchbase-edge-server/config_schema.json),
  cross-checked against the [configuration guide](https://docs.couchbase.com/couchbase-edge-server/current/configuration/edge-server-configuration.html)):
  - `interface` (string, optional) - defaults to `0.0.0.0:59840` if
    omitted entirely; set explicitly above so it's not implicit.
  - `users` (string, optional) - **path to a JSON file**, not an inline
    object. `enable_anonymous_users` (boolean, default `false`) is what
    made the first `curl` above return 401.
  - `databases.<name>.path` (string, required) - must end in `.cblite2`.
  - `databases.<name>.create` (boolean, default `false`) - set `true` so
    first boot creates the file instead of erroring on a missing one.
- **Correction from this repo's own design doc**: `docs/edge-server-design.md`
  originally modeled Edge Server on Sync Gateway's public/admin port split
  (a separate `4985`-style admin port with `/{db}/_user` REST endpoints).
  That's wrong for Edge Server - confirmed there is **one** REST interface,
  and user/role management is the `users` JSON file + `--add-user` CLI
  described above, not an HTTP API at all. The design doc has been
  corrected in its §1 table and §3c callout; this story reflects the
  corrected version, not the original one.

## Open questions / risks

- ~~Whether `docker compose exec ... --add-user` behaves identically to
  running the same binary natively~~ - **resolved**: worked cleanly, no
  permission issues; the file the CLI wrote was immediately readable/
  writable from the host too (bind mount, UID/GID 1000 note from Docker
  Hub didn't end up mattering in practice here).
- **New finding, not anticipated going in**: `users.json`'s real top-level
  format is flat (username → user object), not the `{"roles": {...},
  "users": {...}}` split this story (and story 4) originally assumed. See
  the confirmed example above. Story 4 needs to re-verify its own
  `users.json` example against a real instance before being implemented -
  it currently still shows the old, now-known-wrong shape.
- The exact filename/version on the macOS/Linux native downloads page
  still couldn't be scraped (the page is bot-gated), and the native path
  was never actually exercised this pass (Docker was used instead) - if
  the native path is picked up later, confirm the version shown is 1.1.0+
  when you visit it, and record the exact filename in
  `edge-server/README.md`.
- Whether editing `users.json` (or `config.json`) live-reloads or requires
  a restart is still technically unconfirmed in the sense that only
  "restart works" was tested - no attempt was made to check whether a
  reload-without-restart also works, since restart was sufficient and
  simplest for what this story needed.
- Whether `docker compose exec ... --add-user` behaves identically to
  running the same binary natively (file permissions inside the container
  are UID/GID 1000 per Docker Hub's own notes) - if `users.json` ends up
  unwritable from the host after this, that's the first thing to check.
