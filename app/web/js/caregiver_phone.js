// /caregiver-phone: the caregiver's SIMULATED phone for the emergency redirect. Lock screen, a full-screen ring, a Connected
// screen. No real call or audio exists: the ring is the shared event stream (sse.js) plus GET /api/caregiver-phone/state, and every
// string comes from the server (data/emergency_phrases_*.json). DOM is built with el()/textContent only.
import { onEvent, onReconnect } from "./sse.js";
import { enableSound, soundReady, soundWasEnabled, startRing, stopRing } from "./phone_audio.js";
import { renderConnected, renderIdle, renderRing, tickCountdown, tickTimer } from "./caregiver_phone_view.js";

const POLL_MS = 3000;
const ACK_SHOW_MS = 6000;

const screen = document.getElementById("cp-screen");
const gate = document.getElementById("cp-gate");
let state = null;
let shownKey = "";
let clockOffsetMs = 0;
let ackUntil = 0;
let ackText = "";

async function getJson(url, options) {
  try {
    const res = await fetch(url, options);
    const data = await res.json().catch(() => null);
    return { ok: res.ok, status: res.status, data };
  } catch (err) {
    console.error(err);
    return { ok: false, status: 0, data: null };
  }
}

function refreshGate() {
  gate.hidden = soundReady() || soundWasEnabled();
}
function turnOnSound() {
  enableSound();
  setTimeout(refreshGate, 250);
}
gate.addEventListener("click", turnOnSound);
document.addEventListener("pointerdown", turnOnSound, { once: true });

const actions = {
  async answer(call) {
    stopRing();
    await getJson("/api/caregiver-phone/calls/" + call.id + "/answer", { method: "POST" });
    await sync(true);
  },
  async decline(call) {
    stopRing();
    await getJson("/api/caregiver-phone/calls/" + call.id + "/decline", { method: "POST" });
    await sync(true);
  },
  async hangup(call) {
    await getJson("/api/caregiver-phone/calls/" + call.id + "/hangup", { method: "POST" });
    await sync(true);
  },
  async acknowledge(emergency) {
    const res = await getJson("/api/emergency/" + emergency.id + "/acknowledge", { method: "POST" });
    if (res.ok) {
      ackText = state.words.cg_ack_done;
      ackUntil = Date.now() + ACK_SHOW_MS;
    }
    await sync(true);
  },
};

function paint() {
  if (!state) return;
  const words = state.words;
  document.documentElement.lang = state.lang;
  document.getElementById("cp-sim").textContent = words.cg_sim_note;
  gate.textContent = state.lang === "hi" ? "आवाज़ चालू करने के लिए दबाएं" : "Tap to enable sound";
  const { emergency, call } = state;
  const ringing = emergency && call && call.state === "ringing";
  const connected = emergency && call && call.state === "answered";
  const key = ringing ? "ring:" + call.id : connected ? "conn:" + call.id : Date.now() < ackUntil ? "ack" : "idle";
  if (key === shownKey) {
    if (ringing) tickCountdown(screen, state, clockOffsetMs);
    return;
  }
  shownKey = key;
  if (!ringing) stopRing();
  screen.dataset.mode = ringing ? "ring" : connected ? "connected" : "idle";
  if (ringing) {
    renderRing(screen, state, actions);
    startRing();
  } else if (connected) {
    renderConnected(screen, state, actions, clockOffsetMs);
  } else {
    renderIdle(screen, state, Date.now() < ackUntil ? ackText : null, clockOffsetMs);
  }
}

async function sync(force) {
  const res = await getJson("/api/caregiver-phone/state");
  if (!res.ok || !res.data) return;
  state = res.data;
  state.fetchedAt = Date.now();
  clockOffsetMs = Date.parse(state.now_iso) - state.fetchedAt;
  if (force) shownKey = "";
  paint();
}

for (const type of ["emergency.started", "emergency.changed", "emergency.acknowledged", "emergency.unreached", "caregiver.ringing", "caregiver.answered", "clock.changed", "calls.reset"]) {
  onEvent(type, () => sync(false));
}
onReconnect(() => sync(false));
setInterval(() => {
  sync(false);
  if (state && shownKey.startsWith("conn")) tickTimer(screen, state, clockOffsetMs);
}, POLL_MS);
setInterval(() => {
  if (state && shownKey.startsWith("ring")) tickCountdown(screen, state, clockOffsetMs);
  if (state && shownKey.startsWith("conn")) tickTimer(screen, state, clockOffsetMs);
}, 1000);
refreshGate();
sync(false);
