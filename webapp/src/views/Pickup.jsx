// Pickup board: every order that's fully READY, mark it handed to the
// customer. Full port of app/static/js/pickup.js.
import { useState } from "react";
import { useLiveQuery } from "../edge/query.js";
import { getDoc, saveDoc, createDoc } from "../edge/writes.js";
import { completeOrder } from "../edge/orderLogic.js";
import { STORE_ID, timeAgo } from "../utils.js";

// Explicit field list, not `o.*` - confirmed empirically that
// `SELECT alias.*` always nests the result under the alias key, not just
// in UNNEST projections (a broader version of story 6's original finding -
// see Register.jsx's comment on the same thing). getDoc() re-fetches the
// full order document when actually acting on it, so this query only
// needs display fields.
const BOARD_SQL = `
  SELECT META(o).id AS orderKey, o.orderId, o.orderName, o.storeId, o.customerId,
         o.readyAt, o.items
  FROM _ AS o
  WHERE o.storeId = $storeId AND o.orderStatus = "READY"
  ORDER BY o.readyAt
`;

export default function Pickup() {
  const { data: orders, error } = useLiveQuery("orders", BOARD_SQL, { storeId: STORE_ID });
  const [busyKey, setBusyKey] = useState(null);

  async function markPickedUp(orderKey) {
    setBusyKey(orderKey);
    try {
      const order = await getDoc("orders", orderKey);
      if (!order) throw new Error("Order not found (still syncing?)");
      const { events } = completeOrder(order, {});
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

  if (error) {
    return (
      <div>
        <h1>Pickup Board</h1>
        <div className="sync-banner error">{error.message}</div>
      </div>
    );
  }

  return (
    <div>
      <h1>Pickup Board</h1>
      {orders === null ? (
        <p className="muted">Loading...</p>
      ) : orders.length === 0 ? (
        <p className="empty-state">Nothing waiting for pickup right now.</p>
      ) : (
        <div className="grid board-grid">
          {orders.map((o) => {
            const itemsText = o.items.map((i) => `${i.quantity}x ${i.name}`).join(", ");
            return (
              <div className="ticket" key={o.orderKey}>
                <div className="ticket-head">
                  <span className="order-id">
                    {o.orderName || o.orderId}
                    <i className="info-icon" title={o.orderId}>i</i>
                  </span>
                  <span className="elapsed">Ready {timeAgo(o.readyAt)}</span>
                </div>
                <div>{itemsText}</div>
                <div className="muted" style={{ fontSize: "0.8rem", marginTop: "0.2rem" }}>
                  {o.customerId ? "Loyalty order" : "Guest order"}
                </div>
                <button
                  style={{ width: "100%", marginTop: "0.75rem" }}
                  disabled={busyKey === o.orderKey}
                  onClick={() => markPickedUp(o.orderKey)}
                >
                  Mark Picked Up
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
