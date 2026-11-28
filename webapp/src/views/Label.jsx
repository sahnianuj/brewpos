// Label Station: the moment a line item lands at ANY station, show a
// printable label - before prep starts. Stories 5 (screen) + 6 (write-back)
// combined, since they're the same view.
//
// Revision (2026-08-26): one shared Label Station device now serves BOTH
// stations (not Espresso-only) - printing/acknowledging a label is what
// gates that specific line item onto its OWN station's KDS queue (see
// Kds.jsx's revision note), so a single device has to be able to see and
// act on every station's items, not just one. Each card still shows its
// own station chip so a barista/runner can tell them apart at a glance.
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

const QUEUE_SQL = `
  SELECT META(o).id AS orderKey, o.orderId, o.orderName, o.storeId,
         i.lineItemId, i.name, i.size, i.station, i.customizations
  FROM _ AS o
  UNNEST o.items AS i
  WHERE o.storeId = $storeId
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
  });
  const { data: printedEvents, error: printedError } = useLiveQuery(
    "order_status_events",
    PRINTED_EVENTS_SQL,
    { storeId: STORE_ID }
  );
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

  const error = itemsError || printedError;
  if (error) {
    return (
      <div>
        <h1>Label Station</h1>
        <div className="sync-banner error">{error.message}</div>
      </div>
    );
  }

  return (
    <div>
      <h1>Label Station</h1>
      {items === null ? (
        <p className="muted">Loading...</p>
      ) : queue.length === 0 ? (
        <p className="empty-state">No pending labels. 🎉</p>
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
