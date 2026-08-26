// Manager dashboard: today's orders + a few rollup stats. Read-only (never
// writes) - full port of app/static/js/manager.js.
import { useLiveQuery } from "../edge/query.js";
import { STORE_ID, money, timeAgo, statusLabel } from "../utils.js";

// Explicit field list, not `o.*` - see Register.jsx's comment: `SELECT
// alias.*` always nests the result under the alias key, confirmed
// empirically, not just in UNNEST projections as originally found.
const ORDERS_SQL = `
  SELECT o.orderId, o.orderName, o.orderStatus, o.items, o.total,
         o.employeeName, o.channelOrigin, o.createdAt
  FROM _ AS o
  WHERE o.storeId = $storeId
  ORDER BY o.createdAt DESC
  LIMIT 100
`;

export default function Manager() {
  const { data: orders, error } = useLiveQuery("orders", ORDERS_SQL, { storeId: STORE_ID });

  if (error) return <div className="sync-banner error">{error.message}</div>;
  if (orders === null) return <p className="muted">Loading...</p>;

  const active = orders.filter((o) => !["COMPLETED", "CANCELLED"].includes(o.orderStatus));
  const completed = orders.filter((o) => o.orderStatus === "COMPLETED");
  const revenue = completed.reduce((sum, o) => sum + o.total, 0);
  const avg = completed.length ? revenue / completed.length : 0;

  const tiles = [
    ["Orders (loaded)", orders.length],
    ["Active", active.length],
    ["Completed", completed.length],
    ["Revenue (completed)", money(revenue)],
    ["Avg Order Value", money(avg)],
  ];

  return (
    <div>
      <h1>Manager Dashboard</h1>
      <div className="stat-row">
        {tiles.map(([label, value]) => (
          <div className="stat-tile" key={label}>
            <div className="value">{value}</div>
            <div className="label">{label}</div>
          </div>
        ))}
      </div>
      <div className="card table-scroll">
        <table>
          <thead>
            <tr>
              <th>Order</th>
              <th>Status</th>
              <th>Items</th>
              <th>Total</th>
              <th>Cashier</th>
              <th>Channel</th>
              <th>Placed</th>
            </tr>
          </thead>
          <tbody>
            {orders.map((o) => (
              <tr key={o.orderId}>
                <td>
                  {o.orderName || o.orderId}
                  <i className="info-icon" title={o.orderId}>i</i>
                </td>
                <td><span className={`badge ${o.orderStatus}`}>{statusLabel(o.orderStatus)}</span></td>
                <td>{o.items.map((i) => `${i.quantity}x ${i.name}`).join(", ")}</td>
                <td>{money(o.total)}</td>
                <td>{o.employeeName || "Mobile / Self"}</td>
                <td>{o.channelOrigin}</td>
                <td>{timeAgo(o.createdAt)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
