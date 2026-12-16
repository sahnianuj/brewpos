// App shell: gates on device onboarding (story 7), then renders the one
// view this device's role owns. No client-side router - each device/tab
// serves exactly one role for its whole session (set at onboarding), so
// there's no multi-page nav to build, just a role -> view switch.
import { useState } from "react";
import Onboarding from "./onboarding/Onboarding.jsx";
import { ROLES, clearConfig, getConfig, isConfigured } from "./edge/config.js";
import Register from "./views/Register.jsx";
import Kds from "./views/Kds.jsx";
import Pickup from "./views/Pickup.jsx";
import Manager from "./views/Manager.jsx";
import Label from "./views/Label.jsx";
import HeadOffice from "./views/HeadOffice.jsx";

const VIEWS = {
  register: Register,
  "kds-espresso": () => <Kds station="ESPRESSO_BAR" stationLabel="Espresso Bar" />,
  "kds-warming": () => <Kds station="WARMING_STATION" stationLabel="Warming Station" />,
  pickup: Pickup,
  manager: Manager,
  label: Label,
  hq: HeadOffice,
};

export default function App() {
  const [configured, setConfigured] = useState(isConfigured());

  if (!configured) {
    return <Onboarding onDone={() => setConfigured(true)} />;
  }

  const config = getConfig();
  const roleInfo = ROLES[config.role];
  const View = VIEWS[config.role];

  function reset() {
    clearConfig();
    setConfigured(false);
  }

  return (
    <>
      <header className={roleInfo.bridge ? "topbar topbar-hq" : "topbar"}>
        <span className="brand">
          {roleInfo.bridge ? "Head office · Confluent Cloud" : `☕ Brew POS - ${roleInfo.label}`}
        </span>
        <nav>
          <a
            href="#"
            onClick={(e) => {
              e.preventDefault();
              reset();
            }}
          >
            Reset device
          </a>
        </nav>
      </header>
      <main className={roleInfo.bridge ? "page page-hq" : "page"}>
        <View />
      </main>
    </>
  );
}
