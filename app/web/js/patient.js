// The patient's one thread (Phase 3.1): Nadi on the left, the patient on the right, big buttons in the dock. The page
// draws only what GET /api/app/state says, after every action and every SSE doorbell. Every string from the server is
// untrusted: DOM is built with createElement/textContent only. Messages carry stable ids, so a line that arrives twice
// is drawn once.
import { onEvent, onReconnect } from "./sse.js";

const REFRESH_EVENTS = ["setup.changed", "call.ended", "schedule.changed", "calls.reset"];
const SAMPLE_STAGES = ["empty", "agreed"];

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}

async function readJson(res) {
  if (!res.ok) throw new Error("app " + res.status);
  return res.json();
}

export function mountPatientApp() {
  const thread = document.getElementById("pa-thread");
  const dock = document.getElementById("pa-dock");
  let current = null; // the last state drawn
  const seen = new Set(); // message ids already in the thread
  let busy = false;
  let samples = [];

  function bubble(message) {
    const row = node("div", "pa-msg " + (message.who === "nadi" ? "pa-msg--nadi" : "pa-msg--me"));
    const text = node("p", "pa-text", message.text);
    if (message.lang) text.lang = message.lang;
    row.append(text);
    if (message.label) row.append(node("p", "hint", message.label));
    return row;
  }

  function dockButton(label, className, onClick) {
    const b = node("button", "pa-btn " + className, label);
    b.type = "button";
    b.disabled = busy;
    b.addEventListener("click", onClick);
    return b;
  }

  async function post(url, body) {
    if (busy) return;
    busy = true;
    for (const b of dock.querySelectorAll("button")) b.disabled = true;
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: body ? { "Content-Type": "application/json" } : {},
        body: body ? JSON.stringify(body) : undefined,
      });
      if (!res.ok && res.status !== 409) console.error("post " + res.status);
    } catch (err) {
      console.error(err);
    } finally {
      busy = false;
      await refresh(); // a 409 means the page was stale: the refresh is the whole answer
    }
  }

  function drawDock(state) {
    dock.textContent = "";
    for (const reply of state.quick_replies) {
      dock.append(
        dockButton(reply.label, "pa-btn--primary", () => {
          if (reply.kind === "call") post("/api/chat/" + state.prescription_id + "/call");
          else
            post("/api/chat/" + state.prescription_id + "/answer", {
              type: "choice",
              value: reply.id,
              medicine_id: reply.medicine_id,
              expected_version: state.version,
            });
        }),
      );
    }
    if (SAMPLE_STAGES.includes(state.stage)) {
      for (const tile of samples) {
        if (!tile.has_fixture) continue;
        dock.append(
          dockButton("Use sample: " + tile.label, "pa-btn--primary", () =>
            post("/api/chat/sample/" + encodeURIComponent(tile.id)),
          ),
        );
      }
    }
  }

  function clearThread() {
    thread.textContent = "";
    seen.clear();
  }

  function draw(state) {
    if (state.stage === "no_profile") {
      clearThread();
      dock.textContent = "";
      thread.append(node("p", "pa-note", "Nadi is not set up yet. Please ask your family to register you first."));
      const link = node("a", "pa-link", "Family: open setup");
      link.href = "/setup";
      thread.append(link);
      current = state;
      return;
    }
    document.documentElement.lang = state.patient.language;
    if (current === null || current.stage === "no_profile" || state.prescription_id !== current.prescription_id) {
      clearThread();
    }
    for (const message of state.messages) {
      if (seen.has(message.id)) continue;
      seen.add(message.id);
      thread.append(bubble(message));
    }
    thread.scrollTop = thread.scrollHeight;
    current = state;
    drawDock(state);
  }

  async function refresh() {
    try {
      draw(await readJson(await fetch("/api/app/state")));
    } catch (err) {
      console.error(err);
    }
  }

  async function loadSamples() {
    try {
      const data = await readJson(await fetch("/api/samples"));
      samples = data.samples || [];
    } catch (err) {
      console.error(err);
    }
  }

  for (const type of REFRESH_EVENTS) onEvent(type, refresh);
  onReconnect(refresh);
  loadSamples().then(refresh);
  return { refresh };
}

mountPatientApp();
