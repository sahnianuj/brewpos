// Document CRUD against Edge Server - confirmed empirically (story 5/6):
//   - GET /{keyspace}/{id} -> 200 + body (includes "_rev"), or 404.
//   - PUT /{keyspace}/{id} with a body -> 201 on create (no "_rev" needed).
//     For an update, including "_rev" in the JSON body (the value from a
//     prior GET) is enough - no ?rev= query param required, though the
//     query param also works if a body is inconvenient (e.g. DELETE).
//   - DELETE /{keyspace}/{id}?rev=<rev> -> 200. A DELETE without ?rev=
//     fails 409 (Conflict) - confirmed the hard way.
import { fetchJson, keyspace } from "./client.js";

/** Fetches a document by id, or null if it doesn't exist. */
export async function getDoc(collection, id) {
  try {
    return await fetchJson(`/${keyspace(collection)}/${id}`);
  } catch (e) {
    if (e.message.includes(" 404 ")) return null;
    throw e;
  }
}

/** Creates a new document at `id`. Throws if one already exists there. */
export async function createDoc(collection, id, body) {
  return fetchJson(`/${keyspace(collection)}/${id}`, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

/** Saves `doc` (which must carry "_rev" if it's an update, from a prior
 *  getDoc()) back to `id`. */
export async function saveDoc(collection, id, doc) {
  return fetchJson(`/${keyspace(collection)}/${id}`, {
    method: "PUT",
    body: JSON.stringify(doc),
  });
}

export async function deleteDoc(collection, id, rev) {
  return fetchJson(`/${keyspace(collection)}/${id}?rev=${rev}`, { method: "DELETE" });
}

/** Decrements stock_levels.quantityOnHand for one ingredient at one store.
 *  A plain read-modify-write (get, subtract, save with _rev) rather than
 *  an atomic subdocument counter mutation like the old cbl/writes.js used -
 *  Edge Server's REST API wasn't tested for subdocument mutation support,
 *  and a demo's single-register write volume doesn't need the atomicity.
 *  Best-effort: no-ops if the ingredient isn't tracked for this store,
 *  mirroring the old behavior for the same reason (not every menu item's
 *  ingredient needs a matching stock doc in a demo catalog). */
export async function decrementStock(storeId, ingredientId, amount) {
  if (amount <= 0) return;
  const key = `stock::${storeId}::${ingredientId}`;
  const doc = await getDoc("stock_levels", key);
  if (!doc) return;
  doc.quantityOnHand = (doc.quantityOnHand ?? 0) - amount;
  await saveDoc("stock_levels", key, doc);
}
