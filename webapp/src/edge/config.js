// Device config: Edge Server host/port/credential + this device's role.
// Story 7 (device onboarding + role picker) - stored in sessionStorage, the
// browser-tab equivalent of the original Flutter plan's
// `flutter_secure_storage` (Android Keystore-backed). Deliberately weaker -
// credentials are visible in browser storage, same accepted demo-scale
// tradeoff the old app already took for its own shared Capella credential.
//
// sessionStorage, not localStorage: this demo is commonly run from one
// laptop with several tabs standing in for several physical devices -
// localStorage is shared across every tab of the same origin, so onboarding
// as Register in one tab would silently configure every other tab as
// Register too. sessionStorage is isolated per tab, so each tab can be a
// different role. Tradeoff: closing a tab forgets its config (a 5-second
// re-onboard, not a real cost for a demo) - and "duplicate tab"/`Cmd+click`
// on a same-origin link clones the opener's sessionStorage, so use a fresh
// tab (new tab, paste the URL) when you want a blank one, not a duplicate.
const STORAGE_KEY = "brewpos.deviceConfig";

// role -> { label, defaultRoute, nav: [{ to, label }] }. Single source of
// truth for the role picker (onboarding) and the app shell's nav.
export const ROLES = {
  register: { label: "Register", defaultRoute: "/register" },
  "kds-espresso": { label: "KDS - Espresso Bar", defaultRoute: "/kds/espresso" },
  "kds-warming": { label: "KDS - Warming Station", defaultRoute: "/kds/warming" },
  pickup: { label: "Pickup Board", defaultRoute: "/pickup" },
  manager: { label: "Manager Dashboard", defaultRoute: "/manager" },
  label: { label: "Label Station", defaultRoute: "/label" },
  // Act 2 (Confluent): head office, not a store device. It never talks to
  // Edge Server - it reads Confluent Cloud through the HQ bridge (hq/bridge.py),
  // so onboarding asks only for the bridge URL.
  hq: { label: "Head Office", defaultRoute: "/hq", bridge: true },
};

export function getConfig() {
  const raw = sessionStorage.getItem(STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function saveConfig(config) {
  sessionStorage.setItem(STORAGE_KEY, JSON.stringify(config));
}

export function clearConfig() {
  sessionStorage.removeItem(STORAGE_KEY);
}

export function isConfigured() {
  const c = getConfig();
  if (c && ROLES[c.role]?.bridge) return Boolean(c.bridgeUrl);
  return Boolean(c && c.host && c.port && c.username && c.password && c.role);
}
