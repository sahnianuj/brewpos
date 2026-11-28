// Register: browse menu -> customize -> cart -> submit order. Full port of
// the old app/static/js/pos.js, REST/SSE instead of CBL/replication - see
// docs/stories/edge-demo-release/05's "full feature parity" scope.
//
// Catalog collections (menu_items/modifiers/employees/customers) are read
// via a one-shot query at mount (they change rarely - a manager editing the
// menu isn't part of this demo's live loop). Store-switcher is dropped -
// this Edge Server instance is scoped to STORE_ID only.
import { useEffect, useMemo, useState } from "react";
import { runQuery } from "../edge/query.js";
import { createDoc, decrementStock } from "../edge/writes.js";
import { buildModifierIndex, createOrder } from "../edge/orderLogic.js";
import { STORE_ID, money } from "../utils.js";

const SWATCH_COLORS = { BEVERAGE: "#00704A", FOOD: "#1E3932" };
const CATEGORY_ORDER = ["BEVERAGE", "FOOD"];

function swatchColor(item) {
  return SWATCH_COLORS[item.category] || SWATCH_COLORS.BEVERAGE;
}

// Menu photo from the item's `image` path (served from webapp/public/menu/ -
// only the path lives in Couchbase). Falls back to the coloured name tile when
// an item has no image or the file fails to load.
function ItemImage({ item, className }) {
  const [failed, setFailed] = useState(false);
  if (item.image && !failed) {
    return (
      <div className={`${className} has-image`}>
        <img src={item.image} alt={item.name} loading="lazy" onError={() => setFailed(true)} />
      </div>
    );
  }
  return (
    <div className={className} style={{ background: swatchColor(item) }}>
      {item.name}
    </div>
  );
}

export default function Register() {
  const [menuItems, setMenuItems] = useState([]);
  const [modifiersByType, setModifiersByType] = useState({});
  const [modifierIndex, setModifierIndex] = useState(new Map());
  const [employees, setEmployees] = useState([]);
  const [customers, setCustomers] = useState([]);
  const [activeCategory, setActiveCategory] = useState("BEVERAGE");
  const [cart, setCart] = useState([]);
  const [customizeItem, setCustomizeItem] = useState(null);
  const [customerId, setCustomerId] = useState("");
  const [guestName, setGuestName] = useState("");
  const [employeeId, setEmployeeId] = useState("");
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [loadAttempt, setLoadAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;

    (async () => {
      setLoading(true);
      setLoadError(null);
      try {
        // Explicit field lists throughout, not `alias.*` - confirmed
        // empirically that `SELECT alias.*` always nests the result under
        // the alias key (e.g. `{m: {...}}` instead of a flat row), not just
        // in UNNEST projections as story 6 originally found - a broader
        // version of the same finding.
        const [menu, mods, emps, custs] = await Promise.all([
          runQuery(
            "menu_items",
            `SELECT m.itemId, m.name, m.category, m.station, m.availableSizes, m.sizePricing,
                    m.recipe, m.allowedCustomizations, m.isActive, m.image
             FROM _ AS m WHERE m.isActive = true ORDER BY m.category, m.name`
          ),
          runQuery(
            "modifiers",
            `SELECT mo.modifierId, mo.modifierType, mo.label, mo.value, mo.extraCharge
             FROM _ AS mo ORDER BY mo.modifierType, mo.label`
          ),
          runQuery(
            "employees",
            `SELECT e.employeeId, e.displayName, e.storeId, e.role, e.assignedStation
             FROM _ AS e WHERE e.storeId = $storeId ORDER BY e.displayName`,
            { storeId: STORE_ID }
          ),
          runQuery(
            "customers",
            `SELECT c.customerId, c.displayName, c.homeStoreId, c.loyalty
             FROM _ AS c ORDER BY c.displayName`
          ),
        ]);
        if (cancelled) return;
        setMenuItems(menu);
        setModifiersByType(() => {
          const byType = {};
          for (const m of mods) (byType[m.modifierType] ||= []).push(m);
          return byType;
        });
        setModifierIndex(buildModifierIndex(mods));
        setEmployees(emps.filter((e) => e.role === "CASHIER" || e.role === "MANAGER"));
        setCustomers(custs);
        setLoading(false);
      } catch (e) {
        if (cancelled) return;
        console.error("[register] initial load failed", e);
        setLoadError(e);
        setLoading(false);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [loadAttempt]);

  const menuItemsById = useMemo(() => new Map(menuItems.map((m) => [m.itemId, m])), [menuItems]);
  const customersById = useMemo(() => new Map(customers.map((c) => [c.customerId, c])), [customers]);
  const employeesById = useMemo(() => new Map(employees.map((e) => [e.employeeId, e])), [employees]);

  const categories = useMemo(() => {
    const set = [...new Set(menuItems.map((m) => m.category))];
    return set.sort((a, b) => CATEGORY_ORDER.indexOf(a) - CATEGORY_ORDER.indexOf(b));
  }, [menuItems]);

  const visibleItems = menuItems.filter((m) => m.category === activeCategory);
  const isGuest = !customerId;
  const subtotal = cart.reduce((sum, l) => sum + l.lineTotal, 0);

  function addToCart(item, size, customizationChoices, qty) {
    const customizations = [];
    let unitPrice = item.sizePricing[size];
    for (const type of item.allowedCustomizations || []) {
      const value = customizationChoices[type];
      if (!value) continue;
      const mod = (modifiersByType[type] || []).find((m) => m.value === value);
      if (mod) {
        customizations.push({ type, value: mod.value, label: mod.label, extraCharge: mod.extraCharge });
        unitPrice += mod.extraCharge;
      }
    }
    unitPrice = Math.round(unitPrice * 100) / 100;
    setCart((c) => [
      ...c,
      {
        itemId: item.itemId,
        name: item.name,
        size,
        quantity: qty,
        customizations,
        unitPrice,
        lineTotal: Math.round(unitPrice * qty * 100) / 100,
      },
    ]);
    setCustomizeItem(null);
  }

  function removeLine(idx) {
    setCart((c) => c.filter((_, i) => i !== idx));
  }

  async function submitOrder() {
    if (!customerId && !guestName.trim()) {
      setResult({ ok: false, message: "Enter a name for the order before submitting." });
      return;
    }
    const orderName = customerId ? customersById.get(customerId)?.displayName ?? "Loyalty Customer" : guestName.trim();
    const employeeName = employeeId ? employeesById.get(employeeId)?.displayName ?? null : null;

    try {
      const { key, order, events, stockDecrements } = createOrder({
        storeId: STORE_ID,
        customerId: customerId || null,
        orderName,
        employeeId: employeeId || null,
        employeeName,
        channelOrigin: employeeId ? "POS_REGISTER_1" : "MOBILE_APP",
        paymentMethod: "BREW_CARD",
        items: cart.map((l) => ({
          itemId: l.itemId,
          size: l.size,
          quantity: l.quantity,
          customizations: l.customizations.map((c) => ({ type: c.type, value: c.value })),
        })),
        menuItemsById,
        modifierIndex,
      });

      await createDoc("orders", key, order);
      for (const { key: eventKey, event } of events) {
        await createDoc("order_status_events", eventKey, event);
      }
      for (const d of stockDecrements) {
        await decrementStock(d.storeId, d.ingredientId, d.amount);
      }

      setResult({ ok: true, order });
      setCart([]);
      setGuestName("");
    } catch (e) {
      setResult({ ok: false, message: e.message });
      console.error("[register] order submission failed", e);
    }
  }

  if (loadError) {
    return (
      <div className="card" style={{ background: "#fbdcd9" }}>
        <strong>Couldn't load the menu.</strong>
        <p>{loadError.message}</p>
        <p className="muted" style={{ fontSize: "0.85rem" }}>
          Common causes: Edge Server isn't reachable at the host/port from setup, or this browser
          hasn't trusted its HTTPS certificate yet (visit the host URL directly once and accept the
          warning - see webapp/README.md).
        </p>
        <button onClick={() => setLoadAttempt((n) => n + 1)}>Retry</button>
      </div>
    );
  }
  if (loading) return <p className="muted">Loading menu...</p>;

  return (
    <div className="pos-layout">
      <div>
        <h1>Register</h1>
        <div className="controls-row">
          {categories.map((c) => (
            <button
              key={c}
              className={c === activeCategory ? "tab-active" : "secondary"}
              onClick={() => setActiveCategory(c)}
            >
              {c === "BEVERAGE" ? "☕ Beverages" : "🥐 Food"}
            </button>
          ))}
        </div>
        <div className="grid menu-grid">
          {visibleItems.map((m) => {
            const startPrice = Math.min(...Object.values(m.sizePricing));
            return (
              <div key={m.itemId} className="menu-item" onClick={() => setCustomizeItem(m)}>
                <ItemImage item={m} className="swatch grid" />
                <div className="body">
                  <div className="name">{m.name}</div>
                  <div className="price">From {money(startPrice)}</div>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      <div className="card">
        <h2>Order</h2>
        <div className="form-row">
          <label>Store</label>
          <div>{STORE_ID}</div>
        </div>
        <div className="form-row">
          <label htmlFor="employeeSelect">Cashier</label>
          <select id="employeeSelect" value={employeeId} onChange={(e) => setEmployeeId(e.target.value)}>
            <option value="">(Mobile / self-checkout)</option>
            {employees.map((e) => (
              <option key={e.employeeId} value={e.employeeId}>
                {e.displayName} ({e.role})
              </option>
            ))}
          </select>
        </div>
        <div className="form-row">
          <label htmlFor="customerSelect">Loyalty customer</label>
          <select id="customerSelect" value={customerId} onChange={(e) => setCustomerId(e.target.value)}>
            <option value="">(Guest)</option>
            {customers.map((c) => (
              <option key={c.customerId} value={c.customerId}>
                {c.displayName} ({c.loyalty.tier})
              </option>
            ))}
          </select>
        </div>
        <div className="form-row">
          <label htmlFor="guestNameInput">
            Guest name {isGuest && <span style={{ color: "var(--danger)" }}>*</span>}
          </label>
          <input
            id="guestNameInput"
            disabled={!isGuest}
            placeholder={isGuest ? "e.g. Sam" : "(using loyalty name)"}
            value={isGuest ? guestName : ""}
            onChange={(e) => setGuestName(e.target.value)}
          />
        </div>

        <h2>Cart</h2>
        {cart.length === 0 ? (
          <p className="muted">Cart is empty.</p>
        ) : (
          <div>
            {cart.map((line, idx) => (
              <div className="cart-line" key={idx}>
                <div>
                  <div>
                    {line.quantity}x {line.name} ({line.size})
                  </div>
                  {line.customizations.length > 0 && (
                    <div className="meta">{line.customizations.map((c) => c.label).join(", ")}</div>
                  )}
                </div>
                <div style={{ textAlign: "right" }}>
                  <div>{money(line.lineTotal)}</div>
                  <button className="secondary" style={{ marginTop: "0.25rem", fontSize: "0.75rem", padding: "0.2rem 0.5rem" }} onClick={() => removeLine(idx)}>
                    Remove
                  </button>
                </div>
              </div>
            ))}
            <div className="cart-total-row grand">
              <span>Subtotal</span>
              <span>{money(subtotal)}</span>
            </div>
            <div className="muted" style={{ fontSize: "0.8rem" }}>
              Tax + final total calculated at submit.
            </div>
          </div>
        )}

        <button style={{ width: "100%", marginTop: "1rem" }} disabled={cart.length === 0} onClick={submitOrder}>
          Submit Order
        </button>

        {result &&
          (result.ok ? (
            <div className="card" style={{ background: "#d9f2e3", marginTop: "1rem" }}>
              Order for <strong>{result.order.orderName}</strong> submitted - total {money(result.order.total)}.
              <br />
              <span className="muted" style={{ fontSize: "0.8rem" }}>({result.order.orderId})</span>
              <br />
              <span className="muted">Watch the KDS/Label/Pickup views - they'll update live, no refresh needed.</span>
            </div>
          ) : (
            <div className="card" style={{ background: "#fbdcd9", marginTop: "1rem" }}>{result.message}</div>
          ))}
      </div>

      {customizeItem && (
        <CustomizeModal
          item={customizeItem}
          modifiersByType={modifiersByType}
          onCancel={() => setCustomizeItem(null)}
          onAdd={addToCart}
        />
      )}
    </div>
  );
}

function CustomizeModal({ item, modifiersByType, onCancel, onAdd }) {
  const [size, setSize] = useState(item.availableSizes[0]);
  const [choices, setChoices] = useState({});
  const [qty, setQty] = useState(1);

  return (
    <div className="modal-backdrop" onClick={onCancel}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h3>{item.name}</h3>
        <ItemImage item={item} className="swatch grid" />
        <div className="opt-group">
          <div className="opt-label">Size</div>
          {item.availableSizes.map((s) => (
            <label className="opt-choice" key={s}>
              <input type="radio" name="size" checked={size === s} onChange={() => setSize(s)} />
              {s} - {money(item.sizePricing[s])}
            </label>
          ))}
        </div>
        {(item.allowedCustomizations || []).map((type) => {
          const options = modifiersByType[type] || [];
          const allowNone = type !== "MILK_TYPE";
          return (
            <div className="opt-group" key={type}>
              <div className="opt-label">{type.replace("_", " ")}</div>
              {allowNone && (
                <label className="opt-choice">
                  <input
                    type="radio"
                    name={`mod_${type}`}
                    checked={!choices[type]}
                    onChange={() => setChoices((c) => ({ ...c, [type]: undefined }))}
                  />
                  Standard (no charge)
                </label>
              )}
              {options.map((o) => (
                <label className="opt-choice" key={o.value}>
                  <input
                    type="radio"
                    name={`mod_${type}`}
                    checked={choices[type] === o.value}
                    onChange={() => setChoices((c) => ({ ...c, [type]: o.value }))}
                  />
                  {o.label}
                  {o.extraCharge ? ` (+${money(o.extraCharge)})` : ""}
                </label>
              ))}
            </div>
          );
        })}
        <div className="opt-group">
          <div className="opt-label">Quantity</div>
          <input
            type="number"
            min="1"
            max="10"
            style={{ width: "4rem" }}
            value={qty}
            onChange={(e) => setQty(parseInt(e.target.value, 10) || 1)}
          />
        </div>
        <div style={{ display: "flex", gap: "0.5rem", justifyContent: "flex-end", marginTop: "1rem" }}>
          <button className="secondary" onClick={onCancel}>Cancel</button>
          <button onClick={() => onAdd(item, size, choices, qty)}>Add to Order</button>
        </div>
      </div>
    </div>
  );
}
