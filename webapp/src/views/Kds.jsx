// Kitchen Display Screen - shared by KDS Espresso/Warming (passed
// `station`/`stationLabel`). Full port of app/static/js/kds.js.
//
// Unlike the old CBL-JS version, a $station bind parameter through an
// UNNEST alias works fine here (confirmed empirically against Edge
// Server's REST _query - that was a CBL-JS-specific gap, not a general
// SQL++ one). `i.*` nests fields under key "i" instead of flattening -
// turns out this isn't UNNEST-specific at all (see Register.jsx's comment:
// `SELECT alias.*` nests under the alias key for *any* alias, UNNEST or
// not, confirmed empirically) - field list is explicit below to get flat
// rows, same as every other query in this app now.
//
// Station-level access: `kds-1` (shared by both stations) holds Edge
// Server access to every order regardless of station - this query's
// `i.station = $station` filter is what actually narrows it, and is
// load-bearing for access control, not just query shape (story 4's
// finding).
//
// Revision (2026-08-26): a line item no longer appears on KDS the instant
// an order is placed - it now waits for its own Label Station
// "Acknowledge Printed" event first (deliberate workflow change: the label
// goes on the cup before prep starts, so the KDS ticket shouldn't jump the
// queue ahead of it). Same "join two live queries client-side" pattern
// Label.jsx already used for the inverse case (excluding already-printed
// items from ITS OWN queue) - here it's the mirror: only INCLUDE items
// that have a matching printed event. Espresso and Warming stay two fully
// independent queries/queues, exactly as before - this only adds a second
// filter to each, it doesn't merge them.
import { useMemo, useState } from "react";
import { useLiveQuery } from "../edge/query.js";
import { getDoc, saveDoc, createDoc } from "../edge/writes.js";
import { advanceLineItem } from "../edge/orderLogic.js";
import { STORE_ID, timeAgo, statusLabel } from "../utils.js";

const QUEUE_SQL = `
  SELECT META(o).id AS orderKey, o.orderId, o.orderName, o.storeId, o.customerId, o.createdAt,
         i.lineItemId, i.itemId, i.name, i.size, i.station, i.status, i.quantity, i.customizations,
         i.unitPrice, i.lineTotal
  FROM _ AS o
  UNNEST o.items AS i
  WHERE o.storeId = $storeId
    AND i.station = $station
    AND i.status IN ["QUEUED", "IN_PREPARATION"]
    AND o.orderStatus IN ["PAID", "IN_PREPARATION"]
  ORDER BY o.createdAt
`;

const PRINTED_EVENTS_SQL = `
  SELECT e.orderId, e.lineItemId
  FROM _ AS e
  WHERE e.storeId = $storeId
    AND e.scope = "LINE_ITEM"
    AND e.actorRole = "LABEL_STATION"
`;

export default function Kds({ station, stationLabel }) {
  const { data: rawQueue, error } = useLiveQuery("orders", QUEUE_SQL, { storeId: STORE_ID, station });
  const { data: printedEvents, error: printedError } = useLiveQuery(
    "order_status_events",
    PRINTED_EVENTS_SQL,
    { storeId: STORE_ID }
  );
  const [busyKey, setBusyKey] = useState(null);

  const printedSet = useMemo(() => {
    const s = new Set();
    for (const e of printedEvents || []) s.add(`${e.orderId}::${e.lineItemId}`);
    return s;
  }, [printedEvents]);

  // Once an item's status moves past QUEUED (Start was already clicked),
  // it stays on this KDS regardless of the print-gate - the gate only
  // controls when a fresh QUEUED item first appears, not items already in
  // prep. Without this, a mid-prep item would vanish if `printedEvents`
  // hadn't loaded yet on a fresh page load.
  const queue = (rawQueue || []).filter(
    (i) => i.status !== "QUEUED" || printedSet.has(`${i.orderId}::${i.lineItemId}`)
  );

  async function advance(orderKey, lineItemId, newStatus) {
    setBusyKey(`${orderKey}:${lineItemId}`);
    try {
      const order = await getDoc("orders", orderKey);
      if (!order) throw new Error("Order not found (still syncing?)");
      const { events } = advanceLineItem(order, lineItemId, newStatus, {});
      await saveDoc("orders", orderKey, order);
      for (const { key, event } of events) {
        await createDoc("order_status_events", key, event);
      }
    } catch (e) {
      alert(e.message);
    } finally {
      setBusyKey(null);
    }
  }

  const combinedError = error || printedError;
  if (combinedError) {
    return (
      <div>
        <h1>{stationLabel} KDS</h1>
        <div className="sync-banner error">{combinedError.message}</div>
      </div>
    );
  }

  return (
    <div>
      <h1>{stationLabel} KDS</h1>
      {rawQueue === null ? (
        <p className="muted">Loading queue...</p>
      ) : queue.length === 0 ? (
        <p className="empty-state">No pending items for this station. 🎉</p>
      ) : (
        <div className="grid board-grid">
          {queue.map((item) => {
            const ageMinutes = (Date.now() - new Date(item.createdAt)) / 60000;
            const custText = (item.customizations || []).map((c) => c.label).join(", ");
            const nextStatus = item.status === "QUEUED" ? "IN_PREPARATION" : "READY";
            const actionLabel = item.status === "QUEUED" ? "Start" : "Mark Ready";
            const rowKey = `${item.orderKey}:${item.lineItemId}`;
            return (
              <div className={`ticket ${ageMinutes > 4 ? "aging" : ""}`} key={rowKey}>
                <div className="ticket-head">
                  <span className="order-id">
                    {item.orderName || item.orderId}
                    <i className="info-icon" title={item.orderId}>i</i>
                  </span>
                  <span className="elapsed">{timeAgo(item.createdAt)}</span>
                </div>
                <div>
                  <strong>{item.quantity}x {item.name}</strong> - {item.size}
                </div>
                {custText && <div className="customizations">{custText}</div>}
                <div style={{ marginTop: "0.6rem", display: "flex", alignItems: "center", gap: "0.6rem" }}>
                  <span className={`badge ${item.status}`}>{statusLabel(item.status)}</span>
                  <button
                    disabled={busyKey === rowKey}
                    onClick={() => advance(item.orderKey, item.lineItemId, nextStatus)}
                  >
                    {actionLabel}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
