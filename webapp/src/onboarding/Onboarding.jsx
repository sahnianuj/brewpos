// First-launch setup screen (story 7): captures Edge Server host/port,
// this device's credential, and its role - the React-app equivalent of the
// original plan's `flutter_secure_storage` setup screen, extended to a
// role picker across all six roles since this one build serves all of
// them (see edge/config.js's ROLES).
import { useState } from "react";
import { ROLES, saveConfig } from "../edge/config.js";

const ROLE_ENTRIES = Object.entries(ROLES);

export default function Onboarding({ onDone }) {
  const [host, setHost] = useState("localhost");
  const [port, setPort] = useState("8443");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState(ROLE_ENTRIES[0][0]);
  const [bridgeUrl, setBridgeUrl] = useState("http://localhost:8600");
  const [error, setError] = useState("");
  const isBridge = Boolean(ROLES[role]?.bridge);

  function submit(e) {
    e.preventDefault();
    if (isBridge) {
      if (!bridgeUrl) {
        setError("The HQ bridge URL is required.");
        return;
      }
      saveConfig({ role, bridgeUrl: bridgeUrl.replace(/\/+$/, "") });
      onDone();
      return;
    }
    if (!host || !port || !username || !password) {
      setError("All fields are required.");
      return;
    }
    saveConfig({ host, port, username, password, role });
    onDone();
  }

  return (
    <div className="setup-shell">
      <div className="card setup-card">
        <h1>☕ Brew POS - Device Setup</h1>
        <p className="muted">
          Enter this device's Edge Server connection and role. Stored in
          this browser tab only (<code>sessionStorage</code> - closing the
          tab forgets it, and other tabs need their own setup) - not a
          secure credential store, fine for a demo, not for a real
          deployment.
        </p>
        <p className="muted">
          First time on this machine? Edge Server's connection uses a
          self-signed local certificate (needed for HTTP/2 - see{" "}
          <code>edge-server/Caddyfile</code>). If requests fail after
          connecting, visit{" "}
          <code>chrome://flags/#allow-insecure-localhost</code>, enable it,
          and relaunch the browser - or open{" "}
          <code>https://{host || "localhost"}:{port || "8443"}</code>{" "}
          directly once and click through the "not secure" warning.
        </p>
        <form onSubmit={submit}>
          <div className="form-row">
            <label htmlFor="role">Role</label>
            <select id="role" value={role} onChange={(e) => setRole(e.target.value)}>
              {ROLE_ENTRIES.map(([key, r]) => (
                <option key={key} value={key}>
                  {r.label}
                </option>
              ))}
            </select>
          </div>
          {isBridge ? (
            <div className="form-row">
              <label htmlFor="bridgeUrl">HQ bridge URL</label>
              <input id="bridgeUrl" value={bridgeUrl} onChange={(e) => setBridgeUrl(e.target.value)} />
              <span className="muted">Head office reads Confluent Cloud through the HQ bridge (make hq), not Edge Server.</span>
            </div>
          ) : (
            <>
          <div className="form-row">
            <label htmlFor="host">Edge Server host</label>
            <input id="host" value={host} onChange={(e) => setHost(e.target.value)} />
          </div>
          <div className="form-row">
            <label htmlFor="port">Port</label>
            <input id="port" value={port} onChange={(e) => setPort(e.target.value)} />
          </div>
          <div className="form-row">
            <label htmlFor="username">Device username</label>
            <input
              id="username"
              placeholder="e.g. register-1"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </div>
          <div className="form-row">
            <label htmlFor="password">Device password</label>
            <input
              id="password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
            </>
          )}
          {error && <p className="field-error">{error}</p>}
          <button type="submit" style={{ width: "100%" }}>
            Connect
          </button>
        </form>
      </div>
    </div>
  );
}
