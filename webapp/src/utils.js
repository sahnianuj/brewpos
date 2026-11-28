// This Edge Server instance (and its upstream credential) is scoped to
// store 10492 only - see docs/stories/edge-demo-release/03's revision note.
// The old app's per-page store-switcher dropdown is dropped for exactly
// this reason: switching to any other store wouldn't actually sync.
export const STORE_ID = "10492";

// Small formatting helpers shared by every view - ported from the old
// app/static/js/api.js (which held these plus a fetch() wrapper for a
// backend this app never had; only the formatters carried over).

export function money(n) {
  return "$" + Number(n).toFixed(2);
}

export function timeAgo(isoString) {
  const seconds = Math.max(0, Math.floor((Date.now() - new Date(isoString)) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${minutes % 60}m ago`;
}

// Display label for a status enum - only IN_PREPARATION reads differently
// than its raw value ("PREPARING" instead of "IN PREPARATION"); everything
// else just swaps underscores for spaces. Shared by KDS and Manager, which
// both render orderStatus/item status badges.
const STATUS_LABELS = { IN_PREPARATION: "PREPARING" };
export function statusLabel(status) {
  return STATUS_LABELS[status] || status.replace("_", " ");
}
