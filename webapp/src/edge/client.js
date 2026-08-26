// Edge Server REST client - the browser equivalent of the old
// app/static/js/cbl/client.js, but there's no local database here at all.
// Couchbase Lite for JavaScript cannot connect to Edge Server (a documented
// SDK limitation - see docs/edge-server-design.md §3), so every read/write
// is a plain HTTP call to Edge Server's REST API (§3b: "any plain HTTP
// client"), through the Caddy CORS proxy in front of it (Edge Server itself
// sends no CORS headers at all - see edge-server/README.md).
//
// Config (host/port/credential/role) comes from sessionStorage (per-tab,
// so one laptop's tabs can each be a different simulated device), set by
// the onboarding screen (story 7) - see ./config.js.

import { getConfig } from "./config.js";

/** database.scope.collection keyspace - single scope ("pos") for
 *  everything, see docs/data-model.md's revision note. */
export function keyspace(collection) {
  return `store.pos.${collection}`;
}

function baseUrl() {
  const { host, port } = getConfig();
  // https, not http - the CORS proxy terminates TLS with a self-signed
  // cert (Caddy's `tls internal`) specifically to unlock HTTP/2, which is
  // what lets many tabs' SSE connections coexist without hitting the
  // browser's 6-connections-per-origin HTTP/1.1 ceiling - see
  // edge-server/Caddyfile's header comment for the full story. The
  // browser needs to trust this cert once (chrome://flags/#allow-insecure-localhost,
  // or click through the warning) - see Onboarding.jsx.
  return `https://${host}:${port}`;
}

function authHeader() {
  const { username, password } = getConfig();
  return "Basic " + btoa(`${username}:${password}`);
}

/** Thin fetch wrapper - JSON in, JSON out, throws with a readable message
 *  on a non-2xx response instead of leaving the caller to check `.ok`. */
export async function fetchJson(path, options = {}) {
  const res = await fetch(`${baseUrl()}${path}`, {
    ...options,
    headers: {
      Authorization: authHeader(),
      "Content-Type": "application/json",
      ...options.headers,
    },
  });
  if (!res.ok) {
    let detail = "";
    try {
      const body = await res.json();
      detail = body.reason || body.error || JSON.stringify(body);
    } catch {
      detail = res.statusText;
    }
    throw new Error(`Edge Server ${res.status} on ${path}: ${detail}`);
  }
  if (res.status === 204) return null;
  return res.json();
}

export { baseUrl, authHeader };
