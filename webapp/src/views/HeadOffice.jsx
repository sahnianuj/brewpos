// Head Office (Act 2, story 8): what the business sees, from Confluent Cloud.
// It never talks to Edge Server. It loads /hq/snapshot from the HQ bridge
// (hq/bridge.py), then applies the bridge's SSE stream: order, sales, alert
// and health events. All Kafka keys stay in the bridge.
import { useCallback, useEffect, useMemo, useState } from "react";
import { getConfig } from "../edge/config.js";

const STORE_NAMES = { 10492: "Market St & 5th Ave", 20873: "Pike & 4th" };
const LATE_SECONDS = 30; // an order that reached Kafka 30+ s after it was made was held by an outage (normal: ~1 s)
const MINUTES = 60;

const money = (n) => `$${Number(n || 0).toFixed(2)}`;
const hhmm = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "-");
const hhmmss = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "-");
const minuteKey = (ms) => new Date(Math.floor(ms / 60000) * 60000).toISOString().replace(".000Z", "Z");
// A duration as "45 s" under 2 minutes, else "3 min": outages are detected after 30 s now, not 2 min.
const dur = (sec) => (sec < 120 ? `${Math.round(sec)} s` : `${Math.round(sec / 60)} min`);
const todayUtc = () => new Date().toISOString().slice(0, 10);

function emptyState() {
  return { stores: {}, orders: {}, sales: {}, arrivals: {}, alerts: {}, health: null };
}

function fromSnapshot(s) {
  const st = emptyState();
  for (const x of s.stores) st.stores[x.store_id] = x;
  for (const o of s.orders) st.orders[o.order_id] = o;
  for (const r of s.sales) st.sales[`${r.store_id}|${r.minute}`] = r;
  for (const a of s.arrivals) st.arrivals[`${a.store_id}|${a.minute}`] = a.orders;
  for (const a of s.alerts) st.alerts[`${a.store_id}|${a.kind}|${a.last_order_at}`] = a;
  return st;
}

function applyEvent(st, kind, d) {
  const next = { ...st };
  if (kind === "order") {
    const store = next.stores[d.store_id] || { store_id: d.store_id, status: "LIVE", last_order_at: null };
    const last = !store.last_order_at || d.created_at > store.last_order_at ? d.created_at : store.last_order_at;
    next.stores = { ...next.stores, [d.store_id]: { ...store, last_order_at: last } };
    next.orders = { ...next.orders, [d.order_id]: d };
    if (d.first_seen && !st.orders[d.order_id]) { // an order the snapshot already counted isn't counted twice
      const k = `${d.store_id}|${minuteKey(Date.parse(d.first_arrived_at))}`;
      next.arrivals = { ...next.arrivals, [k]: (next.arrivals[k] || 0) + 1 };
    }
  } else if (kind === "sales") {
    next.sales = { ...next.sales, [`${d.store_id}|${d.minute}`]: d };
  } else if (kind === "alert") {
    next.alerts = { ...next.alerts, [`${d.store_id}|${d.kind}|${d.last_order_at}`]: d };
    // The store's status is its LATEST alert by detected_at (the bridge's rule), recomputed here rather than taken
    // from d.store_status: after a reconnect, events and the snapshot can land in either order, and an older
    // QUIET applied after a newer BACK must not leave the tile QUIET.
    const latest = Object.values(next.alerts)
      .filter((a) => a.store_id === d.store_id)
      .reduce((a, b) => (b.detected_at > a.detected_at ? b : a));
    const store = next.stores[d.store_id] || { store_id: d.store_id, last_order_at: null };
    next.stores = {
      ...next.stores,
      [d.store_id]: { ...store, status: latest.kind === "QUIET" ? "QUIET" : "LIVE", status_since: latest.detected_at },
    };
  } else if (kind === "health") {
    next.health = d;
  }
  return next;
}

// Outage periods for one store, from its alerts: a BACK covers the gap it reports;
// a QUIET that is still the store's latest alert is open until now.
function outageBands(alerts, store, storeStatus, now) {
  const mine = alerts.filter((a) => a.store_id === store);
  const bands = mine
    .filter((a) => a.kind === "BACK")
    .map((a) => ({ from: Date.parse(a.detected_at) - a.gap_minutes * 60000, to: Date.parse(a.detected_at) }));
  if (storeStatus?.status === "QUIET") {
    const quiet = mine.filter((a) => a.kind === "QUIET").sort((a, b) => b.detected_at.localeCompare(a.detected_at))[0];
    if (quiet) bands.push({ from: Date.parse(quiet.last_order_at), to: now });
  }
  return bands;
}

export default function HeadOffice() {
  const { bridgeUrl } = getConfig();
  const [st, setSt] = useState(emptyState);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState("");
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    let cancelled = false;
    // Stream events that arrive while a snapshot is loading wait here and are applied ON TOP of it. Otherwise the
    // snapshot (taken a moment earlier) would overwrite them, e.g. a BACK that landed during the reload after a
    // bridge restart, and the tile would stay QUIET until the store's next alert.
    let buffer = null;
    async function load() {
      buffer = [];
      try {
        const res = await fetch(`${bridgeUrl}/hq/snapshot`);
        if (!res.ok) throw new Error(`snapshot ${res.status}`);
        const snap = await res.json();
        if (!cancelled) {
          const pending = buffer;
          setSt((prev) => pending.reduce((acc, [kind, d]) => applyEvent(acc, kind, d),
                                         { ...fromSnapshot(snap), health: prev.health }));
          setError("");
        }
      } catch (e) {
        if (!cancelled) setError(`Can't reach the HQ bridge at ${bridgeUrl} (${e.message}). Is make hq running?`);
      } finally {
        buffer = null;
      }
    }
    // Open the stream first, then load the snapshot, so nothing falls between the two.
    const es = new EventSource(`${bridgeUrl}/hq/stream`);
    let dropped = false;
    es.onopen = () => {
      setConnected(true);
      if (dropped) load(); // reconnected (e.g. the bridge restarted): events were missed, so reload the snapshot
      dropped = false;
    };
    es.onerror = () => {
      setConnected(false);
      dropped = true;
    };
    for (const kind of ["order", "sales", "alert", "health"]) {
      es.addEventListener(kind, (e) => {
        const d = JSON.parse(e.data);
        if (buffer) buffer.push([kind, d]);
        else setSt((prev) => applyEvent(prev, kind, d));
      });
    }
    load();
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      cancelled = true;
      es.close();
      clearInterval(tick);
    };
  }, [bridgeUrl]);

  const stores = Object.values(st.stores).sort((a, b) => a.store_id.localeCompare(b.store_id));
  const alerts = Object.values(st.alerts).sort((a, b) => b.detected_at.localeCompare(a.detected_at));
  const today = todayUtc();
  const totals = useMemo(() => {
    const t = {};
    for (const r of Object.values(st.sales)) {
      if (!r.minute.startsWith(today)) continue;
      const x = (t[r.store_id] ||= { orders: 0, revenue: 0 });
      x.orders += r.orders;
      x.revenue += r.revenue;
    }
    return t;
  }, [st.sales, today]);
  const lag = st.health ? Object.values(st.health.lag).reduce((a, b) => a + b, 0) : null;

  return (
    <div className="hq">
      <div className="hq-strip" aria-label="Pipeline status">
        <span className={connected ? "hq-dot ok" : "hq-dot bad"} aria-hidden="true">●</span>
        <span>{connected ? "pipeline live" : "bridge disconnected"}</span>
        <span>lag {lag ?? "-"}</span>
        <span>{st.health ? st.health.orders_per_minute : "-"} orders/min</span>
      </div>
      {error && <div className="sync-banner error">{error}</div>}

      <section className="hq-panel hq-stores">
        <h2>Stores</h2>
        <div className="hq-tiles">
          {stores.length === 0 && <p className="empty-state">No orders today yet.</p>}
          {stores.map((s) => (
            <StoreTile key={s.store_id} store={s} totals={totals[s.store_id]} now={now} />
          ))}
        </div>
      </section>

      <section className="hq-panel hq-alerts">
        <h2>Alerts</h2>
        {alerts.length === 0 ? (
          <p className="muted">No alerts today. Every store is selling.</p>
        ) : (
          <ul className="hq-alert-list">
            {alerts.map((a) => (
              <li key={`${a.store_id}|${a.kind}|${a.last_order_at}`} className={a.kind === "QUIET" ? "quiet" : "back"}>
                <span className="hq-time">{hhmmss(a.detected_at)}</span>
                <span>{a.store_id}</span>
                <strong>{a.kind === "QUIET" ? "⚠ QUIET" : "✓ BACK"}</strong>
                <span>
                  {a.kind === "QUIET"
                    ? `no sync since ${hhmmss(a.last_order_at)}`
                    : `off ${dur(a.gap_minutes * 60)} · ${a.backlog_orders} orders caught up`}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <SalesChart st={st} stores={stores} alerts={alerts} now={now} />

      <section className="hq-panel hq-orders">
        <h2>Live orders</h2>
        <LiveOrders orders={st.orders} />
      </section>

      <FinancePanel bridgeUrl={bridgeUrl} alerts={alerts} />
    </div>
  );
}

function StoreTile({ store, totals, now }) {
  const quiet = store.status === "QUIET";
  const since = store.status_since ? Math.max(0, (now - Date.parse(store.status_since)) / 1000) : null;
  return (
    <div className={quiet ? "hq-tile quiet" : "hq-tile live"}>
      <div className="hq-tile-name">
        {store.store_id} {STORE_NAMES[store.store_id] || ""}
      </div>
      <div className="hq-tile-status">
        <span aria-hidden="true">{quiet ? "⚠" : "●"}</span> {quiet ? "QUIET" : "LIVE"}
        {quiet && since !== null && <span className="hq-tile-since"> {dur(since)}</span>}
      </div>
      <div>last order {hhmm(store.last_order_at)}</div>
      <div>
        today {totals?.orders ?? 0} · {money(totals?.revenue)}
      </div>
    </div>
  );
}

function SalesChart({ st, stores, alerts, now }) {
  const [store, setStore] = useState("10492");
  const [mode, setMode] = useState("made");
  const end = Math.floor(now / 60000) * 60000;
  const minutes = Array.from({ length: MINUTES }, (_, i) => end - (MINUTES - 1 - i) * 60000);
  const values = minutes.map((m) => {
    const k = `${store}|${minuteKey(m)}`;
    return mode === "made" ? st.sales[k]?.orders || 0 : st.arrivals[k] || 0;
  });
  const max = Math.max(3, ...values);
  const W = 1360, H = 130, PAD = 28, bw = (W - PAD) / MINUTES;
  const x = (ms) => PAD + ((ms - minutes[0]) / 60000) * bw;
  const bands = outageBands(alerts, store, st.stores[store], now);
  const ids = stores.map((s) => s.store_id);
  if (!ids.includes(store)) ids.push(store);

  return (
    <section className="hq-panel hq-chart">
      <div className="hq-chart-head">
        <h2>
          Sales per minute · counted by when orders {mode === "made" ? "were made" : "arrived"}
        </h2>
        <label>
          store{" "}
          <select value={store} onChange={(e) => setStore(e.target.value)}>
            {ids.map((id) => (
              <option key={id} value={id}>
                {id}
              </option>
            ))}
          </select>
        </label>
        <div className="hq-toggle" role="radiogroup" aria-label="Count by">
          {["made", "arrived"].map((m) => (
            <button key={m} role="radio" aria-checked={mode === m} className={mode === m ? "on" : ""} onClick={() => setMode(m)}>
              when {m}
            </button>
          ))}
        </div>
      </div>
      <svg viewBox={`0 0 ${W} ${H + 18}`} className="hq-svg" role="img" aria-label={`Orders per minute, last ${MINUTES} minutes, store ${store}`}>
        {bands.map((b, i) => {
          const from = Math.max(b.from, minutes[0]);
          const to = Math.min(b.to, end + 60000);
          return to > from ? <rect key={i} x={x(from)} y={0} width={x(to) - x(from)} height={H} className="hq-band" /> : null;
        })}
        {[0, Math.ceil(max / 2), max].map((v) => (
          <g key={v}>
            <line x1={PAD} x2={W} y1={H - (v / max) * (H - 10)} y2={H - (v / max) * (H - 10)} className="hq-grid" />
            <text x={PAD - 6} y={H - (v / max) * (H - 10) + 4} className="hq-axis" textAnchor="end">{v}</text>
          </g>
        ))}
        {values.map((v, i) =>
          v ? <rect key={i} x={PAD + i * bw + 1} y={H - (v / max) * (H - 10)} width={bw - 2} height={(v / max) * (H - 10)} className="hq-bar"><title>{`${hhmm(new Date(minutes[i]).toISOString())}: ${v} orders`}</title></rect> : null,
        )}
        {minutes.map((m, i) =>
          i % 10 === 0 ? <text key={m} x={PAD + i * bw} y={H + 15} className="hq-axis">{hhmm(new Date(m).toISOString())}</text> : null,
        )}
      </svg>
      <p className="muted hq-note">
        {mode === "made"
          ? "From sales_per_store_minute: outage orders land in the minute they were made."
          : "By arrival at Confluent: a gap during the outage, then a spike when the store reconnects."}
        {bands.length > 0 && " Shaded: the store's outage."}
      </p>
    </section>
  );
}

function LiveOrders({ orders }) {
  const list = Object.values(orders)
    .sort((a, b) => b.first_arrived_at.localeCompare(a.first_arrived_at))
    .slice(0, 8);
  if (list.length === 0) return <p className="empty-state">Waiting for orders…</p>;
  return (
    <ul className="hq-order-list">
      {list.map((o) => (
        <li key={o.order_id}>
          <div className="hq-order-row">
            <span className="hq-time">{hhmmss(o.first_arrived_at)}</span>
            <span>{o.store_id}</span>
            <span className="hq-order-id">{o.order_id}</span>
            <span>{money(o.total)}</span>
            <span className="muted">made {hhmm(o.created_at)}</span>
          </div>
          {o.lag_seconds >= LATE_SECONDS && (
            <div className="hq-late">⟲ arrived {dur(o.lag_seconds)} late (outage)</div>
          )}
        </li>
      ))}
    </ul>
  );
}

// DuckDB returns UTC timestamps as "YYYY-MM-DD HH:MM:SS": show them in local time like the rest of the screen.
function cell(column, v) {
  if (column === "revenue" || column === "total") return money(v);
  if (typeof v === "string" && /^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/.test(v)) return hhmmss(v.replace(" ", "T") + "Z");
  return String(v);
}

function FinancePanel({ bridgeUrl, alerts }) {
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lastBack = alerts.find((a) => a.kind === "BACK");

  const run = useCallback(
    async (body, title) => {
      setBusy(true);
      setError("");
      try {
        const res = await fetch(`${bridgeUrl}/hq/finance/query`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || res.status);
        setResult({ ...data, title });
      } catch (e) {
        setError(`Query failed: ${e.message}`);
      } finally {
        setBusy(false);
      }
    },
    [bridgeUrl],
  );

  function outageQuery() {
    const end = Date.parse(lastBack.detected_at);
    const start = end - lastBack.gap_minutes * 60000;
    run(
      { query: "outage", store: lastBack.store_id, start: new Date(start).toISOString(), end: new Date(end).toISOString() },
      `orders ${lastBack.store_id} made during its outage`,
    );
  }

  return (
    <section className="hq-panel hq-finance">
      <div className="hq-chart-head">
        <h2>Finance{result ? ` · ${result.title}` : " · today"}</h2>
        <button disabled={busy} onClick={() => run({ query: "today" }, "today")}>
          {busy ? "Running…" : "Run query"}
        </button>
        {lastBack && (
          <button disabled={busy} className="secondary" onClick={outageQuery}>
            Outage orders
          </button>
        )}
      </div>
      {error && <p className="field-error">{error}</p>}
      {result ? (
        <>
          <table className="hq-table">
            <thead>
              <tr>{result.columns.map((c) => <th key={c}>{c.replace(/_utc$/, "")}</th>)}</tr>
            </thead>
            <tbody>
              {result.rows.map((r, i) => (
                <tr key={i}>
                  {r.map((v, j) => (
                    <td key={j}>{cell(result.columns[j], v)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted hq-note">
            Iceberg table via Tableflow · query {(result.elapsed_ms / 1000).toFixed(1)} s
          </p>
        </>
      ) : (
        <p className="muted">Finance reads the orders Iceberg table (Tableflow) with SQL: no ETL, no overnight extract.</p>
      )}
    </section>
  );
}
