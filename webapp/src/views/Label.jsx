// Label Station: the moment a line item lands at its station, show a
// printable label - before prep starts. Stories 5 (screen) + 6 (write-back)
// combined, since they're the same view.
//
// Station-level narrowing (only this device's station) happens client-side
// here, same as KDS - `label-1` (or any label-station credential) can read
// every order regardless of station via Edge Server's local RBAC; the
// `i.station = $station` filter below is what actually narrows the queue,
// and is load-bearing for access control, not just query shape (story 4).
//
// "Already printed" exclusion: story 6's write-back records an
// order_status_event (scope=LINE_ITEM, actorRole=LABEL_STATION) per
// acknowledged item - fetched as its own live query and joined client-side
// against the label queue, rather than a single combined query (Edge
// Server's ad-hoc SQL++ is plain SELECT-only, no subquery/join tested).
import { useMemo, useState } from "react";
import { useLiveQuery } from "../edge/query.js";
import { createDoc } from "../edge/writes.js";
import { newEventIds } from "../edge/ids.js";
import { STORE_ID } from "../utils.js";

// This device's station - hardcoded here rather than read from role config,
// since Edge Server's local RBAC has no per-station primitive anyway (both
// stations share one `label-1` credential, per story 4) - a real fleet
// would run one label device per station, each pointed at its own station
// via this same constant (or a future onboarding field, not built this
// release - see story 7's "no role beyond the six" out-of-scope note).
const STATION = "ESPRESSO_BAR";
const STATION_LABEL = "Espresso Bar";

const QUEUE_SQL = `
  SELECT META(o).id AS orderKey, o.orderId, o.orderName, o.storeId,
         i.lineItemId, i.name, i.size, i.station, i.customizations
  FROM _ AS o
  UNNEST o.items AS i
  WHERE o.storeId = $storeId
    AND i.station = $station
`;

const PRINTED_EVENTS_SQL = `
  SELECT e.orderId, e.lineItemId
  FROM _ AS e
  WHERE e.storeId = $storeId
    AND e.scope = "LINE_ITEM"
    AND e.actorRole = "LABEL_STATION"
`;

export default function Label() {
  const { data: items, error: itemsError } = useLiveQuery("orders", QUEUE_SQL, {
    storeId: STORE_ID,
    station: STATION,
  });
  const { data: printedEvents } = useLiveQuery("order_status_events", PRINTED_EVENTS_SQL, {
    storeId: STORE_ID,
  });
  const [printPreview, setPrintPreview] = useState(null);
  const [busyKey, setBusyKey] = useState(null);

  const printedSet = useMemo(() => {
    const s = new Set();
    for (const e of printedEvents || []) s.add(`${e.orderId}::${e.lineItemId}`);
    return s;
  }, [printedEvents]);

  const queue = (items || []).filter((i) => !printedSet.has(`${i.orderId}::${i.lineItemId}`));

  async function acknowledgePrinted(item) {
    const rowKey = `${item.orderKey}:${item.lineItemId}`;
    setBusyKey(rowKey);
    try {
      const { key, eventId } = newEventIds(item.orderId);
      await createDoc("order_status_events", key, {
        type: "order_status_event",
        eventId,
        orderId: item.orderId,
        storeId: item.storeId,
        scope: "LINE_ITEM",
        lineItemId: item.lineItemId,
        fromStatus: "QUEUED",
        toStatus: "QUEUED",
        station: item.station,
        actorId: "label-station",
        actorRole: "LABEL_STATION",
        note: "label printed",
        timestamp: new Date().toISOString().replace(/\.\d+Z$/, "Z"),
      });
    } catch (e) {
      alert(e.message);
    } finally {
      setBusyKey(null);
    }
  }

  return (
    <div>
      <h1>Label Station - {STATION_LABEL}</h1>
      {itemsError && <div className="sync-banner error">{itemsError.message}</div>}
      {items === null ? (
        <p className="muted">Loading...</p>
      ) : queue.length === 0 ? (
        <p className="empty-state">No pending labels for this station. 🎉</p>
      ) : (
        <div className="grid board-grid">
          {queue.map((item) => {
            const custText = (item.customizations || []).map((c) => `+ ${c.label}`);
            const rowKey = `${item.orderKey}:${item.lineItemId}`;
            return (
              <div className="label-card" key={rowKey}>
                <div className="label-head">
                  <span>Order Label</span>
                  <span>Store {item.storeId}</span>
                </div>
                <div className="label-for">For</div>
                <div className="label-name">{item.orderName || "Guest"}</div>
                <div className="label-item">{item.name}</div>
                <div className="label-size">{item.size}</div>
                {custText.length === 0 ? (
                  <div className="label-custom-line muted">No customizations</div>
                ) : (
                  custText.map((c, i) => (
                    <div className="label-custom-line" key={i}>
                      <span>{c}</span>
                    </div>
                  ))
                )}
                <div className="label-station-row">
                  <strong>[{item.station === "ESPRESSO_BAR" ? "ESPRESSO BAR" : "WARMING STATION"}]</strong>
                  <span>printed {new Date().toLocaleTimeString()}</span>
                </div>
                <div className="label-footer">
                  <span>{item.orderId} &middot; {item.lineItemId}</span>
                </div>
                <div className="label-actions">
                  <button className="secondary" onClick={() => setPrintPreview(item)}>
                    Simulate Print
                  </button>
                  <button disabled={busyKey === rowKey} onClick={() => acknowledgePrinted(item)}>
                    Acknowledge Printed
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {printPreview && (
        <div className="modal-backdrop" onClick={() => setPrintPreview(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>Printer output (simulated)</h3>
            <pre style={{ fontFamily: "monospace", whiteSpace: "pre-wrap" }}>
{`ORDER LABEL             STORE ${printPreview.storeId}

FOR
${printPreview.orderName || "Guest"}

${printPreview.name}
${printPreview.size}

${(printPreview.customizations || []).map((c) => `+ ${c.label}`).join("\n") || "No customizations"}

[${printPreview.station === "ESPRESSO_BAR" ? "ESPRESSO BAR" : "WARMING STATION"}]
${printPreview.orderId} - ${printPreview.lineItemId}`}
            </pre>
            <button className="secondary" onClick={() => setPrintPreview(null)}>Close</button>
          </div>
        </div>
      )}
    </div>
  );
}
