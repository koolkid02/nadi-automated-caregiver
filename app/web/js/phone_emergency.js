// The emergency redirect on the patient's SIMULATED phone: a status strip over the screen ("Nadi is contacting Priya
// (simulated)", then "Connected to Priya (simulated)") and the demo controls (open the caregiver phone, simulate an emergency).
// Nothing here places a real call. Text comes from the server (data/emergency_phrases_*.json). textContent only.
import { el } from "./cg_common.js";
import { onEvent, onReconnect } from "./sse.js";

const POLL_MS = 5000;

async function getJson(url, options) {
  try {
    const res = await fetch(url, options);
    const data = await res.json().catch(() => null);
    return { ok: res.ok, data };
  } catch (err) {
    console.error(err);
    return { ok: false, data: null };
  }
}

export function mountEmergencyStrip(frame) {
  const strip = el("div", "ph-emerg", "", { role: "status", "aria-live": "polite" });
  strip.hidden = true;
  frame.append(strip);
  async function refresh() {
    const res = await getJson("/api/emergency/state");
    const active = res.ok && res.data && res.data.active;
    strip.hidden = !active;
    strip.dataset.status = active ? active.status : "";
    strip.textContent = active ? active.line || "" : "";
  }
  for (const type of ["emergency.started", "emergency.changed", "emergency.acknowledged", "emergency.unreached", "caregiver.ringing", "caregiver.answered", "calls.reset"]) {
    onEvent(type, refresh);
  }
  onReconnect(refresh);
  setInterval(refresh, POLL_MS);
  refresh();
}

// Demo controls: appended to the existing Demo controls panel. Clearly labelled demo; same code path as an urgent word.
export function appendEmergencyDemo(box, result) {
  const open = el("a", "dm-btn dm-btn--secondary dm-link", "Open caregiver phone", { href: "/caregiver-phone", target: "_blank", rel: "noopener" });
  const sim = el("button", "dm-btn dm-btn--secondary", "Simulate emergency (demo)", { type: "button" });
  sim.addEventListener("click", async () => {
    sim.disabled = true;
    const res = await getJson("/api/demo/simulate-emergency", { method: "POST" });
    result.textContent = res.ok && res.data
      ? (res.data.started ? "Demo emergency started: Nadi says “" + res.data.say + "” and rings the caregiver phone (simulated)." : "The family rules do not allow the redirect; Nadi only says: “" + res.data.say + "”")
      : "That did not work. Save the patient profile first.";
    sim.disabled = false;
  });
  box.append(open, sim, el("p", "dm-note", "Demo only: no real call is placed and no real audio is bridged."));
}
