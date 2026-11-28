// Ad-hoc SQL++ queries + live updates against Edge Server.
//
// Confirmed empirically against a live Edge Server 1.1.0 instance (story 5):
//   - POST /{keyspace}/_query, body {"query": "..."} - "query", not
//     "statement" (the latter errors "query is missing").
//   - The collection is implicit in the URL path, so the query body's FROM
//     clause uses a literal underscore (`FROM _`), not the dotted
//     collection name again - confirmed in story 2, re-confirmed here.
//   - Live updates: GET /{keyspace}/_changes?feed=sse&since=now opens a
//     real Server-Sent-Events stream (event: put/del, one event per
//     changed doc) - `feed=eventsource` (the design doc's guess) 400s;
//     `sse` is the correct value. This replaces the old
//     `Query.addChangeListener` local live-query pattern: re-run the query
//     on any event rather than diffing incrementally - simplest correct
//     approach at this demo's scale.
import { useEffect, useState } from "react";
import { baseUrl, authHeader, keyspace } from "./client.js";

/** One-shot query against `collection`. `params` are bound with `$name`
 *  placeholders, same SQL++ dialect as before. */
export async function runQuery(collection, sql, params = {}) {
  // Body key is "params" - confirmed empirically ("args"/"parameters" both
  // 400 with "body must contain a 'params' object"); a query with no bind
  // variables works fine with an empty {} or an omitted key, also
  // confirmed empirically - always including it keeps this simpler.
  const body = { query: sql, params };

  const res = await fetch(`${baseUrl()}/${keyspace(collection)}/_query`, {
    method: "POST",
    headers: { Authorization: authHeader(), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`Edge Server query failed (${res.status}): ${text}`);
  }
  // The ad-hoc query endpoint returns a bare JSON array of rows (confirmed
  // empirically) - not the { results: [...] } shape the doc-fetch/changes
  // endpoints use.
  return res.json();
}

/** Live query: runs `sql` against `collection` once, then re-runs it every
 *  time Edge Server's changes-feed reports a change on that collection.
 *  Returns { data, error, loading }. */
export function useLiveQuery(collection, sql, params = {}) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const paramsKey = JSON.stringify(params);

  useEffect(() => {
    let cancelled = false;
    let es = null;
    let retryTimer = null;

    async function refresh() {
      try {
        const rows = await runQuery(collection, sql, JSON.parse(paramsKey));
        if (!cancelled) {
          setData(rows);
          setError(null);
        }
      } catch (e) {
        if (!cancelled) setError(e);
      }
    }

    function subscribe() {
      const url =
        `${baseUrl()}/${keyspace(collection)}/_changes?feed=sse&since=now`;
      // EventSource can't send an Authorization header, so the changes feed
      // is fetched manually and parsed as SSE instead of using the
      // EventSource API - same auth story as every other Edge Server call.
      // Cost of hand-rolling it: native EventSource auto-reconnects on a
      // dropped connection for free; this doesn't, unless told to - onDrop
      // below is that "told to", confirmed necessary after live views were
      // observed going silent (no more updates) after a stream drop with no
      // reconnect logic in place.
      fetchEventStream(
        url,
        () => {
          if (!cancelled) refresh();
        },
        () => {
          // Stream ended or errored without us having asked it to (onClose
          // below wasn't called first) - reconnect. Refresh immediately
          // too: a change could have landed in the gap between the old
          // stream dying and the new one's `since=now` taking effect, and
          // the new stream won't itself report anything that already
          // happened before it opened.
          if (cancelled) return;
          refresh();
          retryTimer = setTimeout(subscribe, 1000);
        }
      ).then((closer) => {
        es = closer;
        // Catch up once more right after (re)connecting, for the same
        // missed-in-the-gap reason as above - cheap insurance, `refresh()`
        // is just a query re-run.
        if (!cancelled) refresh();
      }).catch((e) => {
        if (cancelled) return;
        setError(e);
        retryTimer = setTimeout(subscribe, 3000);
      });
    }

    refresh();
    subscribe();

    return () => {
      cancelled = true;
      if (es) es();
      if (retryTimer) clearTimeout(retryTimer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [collection, sql, paramsKey]);

  return { data, error, loading: data === null && error === null };
}

/** Opens {url} as a fetch-streamed SSE feed (with our own Authorization
 *  header, unlike the native EventSource API) and calls `onEvent()` once
 *  per "event: put"/"event: del" line received. Calls `onDrop()` if the
 *  stream ends or errors *without* the returned closer having been called
 *  first - i.e. Edge Server or the network closed it, not us - so the
 *  caller can reconnect. Returns a closer function; calling it suppresses
 *  `onDrop` for this stream (an intentional close isn't a drop). */
async function fetchEventStream(url, onEvent, onDrop) {
  const controller = new AbortController();
  let closedByUs = false;
  const res = await fetch(url, {
    headers: { Authorization: authHeader() },
    signal: controller.signal,
  });
  if (!res.ok || !res.body) {
    throw new Error(`Edge Server changes-feed failed (${res.status})`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  (async () => {
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop();
        for (const line of lines) {
          if (line.startsWith("event:")) onEvent();
        }
      }
      // Loop exited via `done: true` - the server closed the stream on its
      // own (idle timeout, restart, etc.), not via our own abort() below.
      if (!closedByUs) onDrop();
    } catch {
      // Either our own abort() (closedByUs is already true by then, so
      // onDrop is correctly skipped) or a genuine network-level failure
      // mid-stream (closedByUs still false - report it as a drop).
      if (!closedByUs) onDrop();
    }
  })();

  return () => {
    closedByUs = true;
    controller.abort();
  };
}
