// The patient's one thread (Phase 3.1): Nadi on the left, the patient on the right, big buttons in the dock. The page
// draws only what GET /api/app/state says, after every action and every SSE doorbell. Every string from the server is
// untrusted: DOM is built with createElement/textContent only; the photo bubble is the sender's own file through an
// object URL. Messages carry stable ids, so a line that arrives twice is drawn once.
import { onEvent, onReconnect } from "./sse.js";
import { unlockAudio, speak, stopSpeaking, holdToTalk } from "./voice_io.js";
import { canRecord } from "./recorder.js";
import { mountCallOverlay } from "./call_overlay.js";
import { mountDemoMenu } from "./patient_demo.js";

const REFRESH_EVENTS = ["setup.changed", "call.ended", "schedule.changed", "calls.reset"];
const START_STAGES = ["empty", "agreed"]; // where a new prescription can be sent
const UPLOAD_URL = "/api/chat/upload";
const POLL_MS = 2500; // the photo is read in the background: ask every 2-3 s
const WORKING_LABEL = "Reading your prescription…";
const SPEAKABLE_KINDS = ["text", "plan", "invite"];
const HEARABLE_KINDS = [...SPEAKABLE_KINDS, "answer", "warning"]; // answers are spoken by the browser voice, never a file
const ASK_URL = "/api/app/ask";
const ASK_VOICE_URL = "/api/app/ask-voice";
const ASK_CONFIG_URL = "/api/app/ask-config";
const VOICE_HINT = "Voice needs localhost or HTTPS — type or tap instead";
const ASK_FAILED = "Sorry, I could not answer that. Please try again.";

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
  let threadRx = null; // the prescription the thread shows
  const seen = new Set(); // message ids already in the thread
  let busy = false;
  let samples = [];
  let pickerOpen = false;
  let greeting = null;
  let localCount = 0;

  // The question composer (D-07): chips, a text box and a held mic, shown once a plan is saved.
  let askConfig = null; // the last GET /api/app/ask-config
  let composer = null; // {key, root, chips, input, send, mic, tick}
  let asking = false; // a question is being answered: every composer control waits
  let micLocked = false; // the answer is being spoken: the mic waits (half duplex)

  // The photo being read, or one that could not be read: local to this page, never stored.
  let reading = null; // {rxId, status}
  let failed = false;
  let photoUrl = null;
  let pollTimer = null;
  let pollToken = 0;

  // Speech: nothing is spoken before the first tap (browsers refuse it).
  let unlocked = false;
  let pendingNewest = null;
  let queue = [];
  let pumping = false;
  let speechToken = 0;
  const detached = node("div", ""); // speak() writes its captions here; the bubble already shows the words

  const photoInput = node("input");
  photoInput.type = "file";
  photoInput.accept = "image/*";
  photoInput.setAttribute("capture", "environment");
  photoInput.hidden = true;
  photoInput.setAttribute("aria-label", "Prescription photo");
  document.body.append(photoInput);

  // ---- speech -------------------------------------------------------------

  function silence() {
    speechToken += 1;
    queue = [];
    pendingNewest = null;
    stopSpeaking();
  }

  async function pump() {
    if (pumping) return;
    pumping = true;
    try {
      while (queue.length) {
        const mine = speechToken;
        const message = queue.shift();
        const spoken = await speak([{ text: message.text, lang: message.lang, audio_url: message.audio_url }], detached);
        if (mine !== speechToken) break; // a Hear tap or a ringing call took over
        if (!spoken) {
          queue = []; // no voice here: the words are on screen, do not wait on every line
          break;
        }
      }
    } finally {
      pumping = false;
    }
  }

  function enqueue(message) {
    queue.push(message);
    pump();
  }

  document.addEventListener(
    "pointerdown",
    () => {
      unlockAudio();
      unlocked = true;
      if (pendingNewest) {
        const message = pendingNewest;
        pendingNewest = null;
        enqueue(message);
      }
    },
    { capture: true, once: true },
  );

  async function hear(message, row) {
    silence();
    for (const old of row.querySelectorAll(".pa-novoice")) old.remove();
    const mine = speechToken;
    const spoken = await speak([{ text: message.text, lang: message.lang, audio_url: message.audio_url }], detached);
    if (!spoken && mine === speechToken) {
      row.append(node("p", "hint pa-novoice", "No voice on this device. Read the words above."));
    }
  }

  // ---- the thread ---------------------------------------------------------

  function bubble(message) {
    if (message.kind === "summary") {
      // What a call recorded: one quiet line in the middle, never read aloud (the call was).
      const line = node("div", "pa-msg pa-msg--summary");
      const words = node("p", "pa-text", message.text);
      if (message.lang) words.lang = message.lang;
      line.append(words);
      return line;
    }
    const plan = message.kind === "plan" ? " pa-msg--plan" : message.kind === "warning" ? " pa-msg--warning" : "";
    const row = node("div", "pa-msg " + (message.who === "nadi" ? "pa-msg--nadi" : "pa-msg--me") + plan);
    const text = node("p", "pa-text", message.text);
    if (message.lang) text.lang = message.lang;
    row.append(text);
    if (message.label) row.append(node("p", "hint", message.label));
    if (message.who === "nadi" && HEARABLE_KINDS.includes(message.kind)) {
      const button = node("button", "pa-hear", "Hear");
      button.type = "button";
      button.setAttribute("aria-label", "Hear this message");
      button.addEventListener("click", () => hear(message, row));
      row.append(button);
    }
    return row;
  }

  function addMessage(message) {
    if (seen.has(message.id)) return;
    seen.add(message.id);
    thread.append(bubble(message));
    if (message.who === "nadi" && SPEAKABLE_KINDS.includes(message.kind)) {
      if (unlocked) enqueue(message);
      else pendingNewest = message;
    }
  }

  function addLocalNadi(text, lang) {
    localCount += 1;
    addMessage({
      id: "local:" + localCount,
      who: "nadi",
      kind: "text",
      text,
      lang: lang || (current && current.patient ? current.patient.language : "en"),
      label: null,
      audio_url: null,
    });
    thread.scrollTop = thread.scrollHeight;
  }

  function addLocalLine(line) {
    // A Nadi line the server sent in an upload or poll answer: drawn once, by its own id.
    addMessage({ ...line, who: "nadi", kind: "text", audio_url: line.audio_url || null });
    thread.scrollTop = thread.scrollHeight;
  }

  function clearThread() {
    thread.textContent = "";
    seen.clear();
    if (photoUrl) {
      URL.revokeObjectURL(photoUrl);
      photoUrl = null;
    }
    removeStatus();
  }

  // The status line of a photo being read: local only, aria-live polite.
  let statusRow = null;
  function showStatus(elapsed) {
    if (!statusRow) {
      statusRow = node("div", "pa-msg pa-msg--nadi pa-status");
      statusRow.setAttribute("aria-live", "polite");
      statusRow.append(node("p", "pa-text", ""));
      thread.append(statusRow);
    }
    statusRow.firstChild.textContent = WORKING_LABEL + " " + Math.round(elapsed || 0) + " s";
    thread.scrollTop = thread.scrollHeight;
  }

  function removeStatus() {
    if (statusRow) statusRow.remove();
    statusRow = null;
  }

  // The sender's own photo as their bubble. It takes the id of the server's "Prescription sent" bubble, so the patient
  // is not shown two sender bubbles.
  function addPhotoBubble(file, rxId) {
    const row = node("div", "pa-msg pa-msg--me");
    const img = node("img", "pa-photo");
    img.alt = "The prescription photo you sent";
    photoUrl = URL.createObjectURL(file);
    img.src = photoUrl;
    row.append(img);
    seen.add(rxId + ":sent");
    thread.append(row);
  }

  function startThread(rxId) {
    clearThread();
    threadRx = rxId;
    if (greeting) addMessage(greeting);
  }

  // ---- the dock -----------------------------------------------------------

  function dockButton(label, className, onClick) {
    const b = node("button", "pa-btn " + className, label);
    b.type = "button";
    b.disabled = busy;
    b.addEventListener("click", onClick);
    return b;
  }

  function setBusy(value) {
    busy = value;
    for (const b of dock.querySelectorAll("button")) b.disabled = busy;
    syncComposer();
  }

  async function post(url, body) {
    if (busy) return;
    setBusy(true);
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
      setBusy(false);
      await refresh(); // a 409 means the page was stale: the refresh is the whole answer
    }
  }

  function canStart(state) {
    return !reading && (START_STAGES.includes(state.stage) || failed);
  }

  // ---- the composer: ask about the plan (D-07) -----------------------------------------

  function syncComposer() {
    if (!composer) return;
    const off = busy || asking;
    for (const chip of composer.chips) chip.disabled = off;
    composer.input.disabled = off;
    composer.send.disabled = off;
    if (composer.mic) composer.mic.disabled = off || micLocked;
  }

  function localBubble(who, kind, text, lang, label) {
    localCount += 1;
    addMessage({ id: "local:" + localCount, who, kind, text, lang, label: label || null, audio_url: null });
    thread.scrollTop = thread.scrollHeight;
  }

  function showThinking() {
    const row = node("div", "pa-msg pa-msg--nadi pa-status");
    row.setAttribute("aria-live", "polite");
    row.append(node("p", "pa-text", "…"));
    thread.append(row);
    thread.scrollTop = thread.scrollHeight;
    return row;
  }

  // The answer: a Nadi bubble with an honest note, spoken by the browser voice. Nothing is stored; a reload clears it.
  async function showAnswer(body) {
    const config = askConfig || {};
    const note = body.kind === "plan" ? config.note_plan : body.kind === "model" ? config.note_model : null;
    const kind = body.kind === "warning" ? "warning" : "answer";
    const lang = body.lang || (current && current.patient ? current.patient.language : "en");
    localBubble("nadi", kind, body.answer, lang, note);
    silence();
    micLocked = true;
    syncComposer();
    try {
      await speak([{ text: body.answer, lang, audio_url: null }], detached);
    } finally {
      micLocked = false;
      syncComposer();
    }
  }

  async function settleAsk(send) {
    if (asking) return;
    asking = true;
    syncComposer();
    const thinking = showThinking();
    try {
      const body = await send();
      thinking.remove();
      if (body.heard) localBubble("sender", "text", body.heard, body.lang);
      await showAnswer(body);
    } catch (err) {
      console.error(err);
      thinking.remove();
      localBubble("nadi", "answer", ASK_FAILED, (current && current.patient && current.patient.language) || "en");
    } finally {
      asking = false;
      syncComposer();
    }
  }

  function askQuestion(text) {
    const question = (text || "").trim();
    if (!question || asking) return;
    const lang = askConfig ? askConfig.lang : "en";
    localBubble("sender", "text", question, lang);
    return settleAsk(async () => {
      const res = await fetch(ASK_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: question }),
      });
      if (!res.ok) throw new Error("ask " + res.status);
      return res.json();
    });
  }

  function askByVoice(recorded) {
    return settleAsk(async () => {
      const form = new FormData();
      form.append("audio", recorded.blob, "rec." + recorded.ext);
      const res = await fetch(ASK_VOICE_URL, { method: "POST", body: form });
      if (!res.ok) throw new Error("ask voice " + res.status);
      return res.json();
    });
  }

  function buildComposer(config) {
    const root = node("div", "pa-composer");
    const chips = config.chips.map((chip) => {
      const b = node("button", "pa-btn pa-chip", chip.label);
      b.type = "button";
      b.addEventListener("click", () => askQuestion(chip.text));
      root.append(b);
      return b;
    });
    let mic = null;
    const tick = node("span", "pa-call-count", "");
    if (canRecord()) {
      mic = node("button", "pa-mic", "Hold to talk");
      mic.type = "button";
      holdToTalk(mic, {
        maxMs: 15000,
        onTick: (remaining) => {
          tick.textContent = remaining == null ? "" : Math.ceil(remaining / 1000) + " s left";
        },
        onAudio: (recorded) => askByVoice(recorded),
        onError: (message) => localBubble("nadi", "answer", message, config.lang),
      });
      root.append(mic, tick);
    } else {
      root.append(node("p", "hint", VOICE_HINT));
    }
    const form = node("form", "pa-ask");
    const input = node("input");
    input.type = "text";
    input.maxLength = config.max_chars;
    input.placeholder = config.hint;
    input.setAttribute("aria-label", config.hint);
    input.autocomplete = "off";
    const send = node("button", "pa-btn pa-ask-send", config.send);
    send.type = "submit";
    form.append(input, send);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const text = input.value;
      input.value = "";
      askQuestion(text);
    });
    root.append(form);
    return { key: JSON.stringify(config), root, chips, input, send, mic, tick };
  }

  // The same composer element is reused on every dock redraw, so a half-typed question survives a refresh.
  function composerFor(config) {
    const key = JSON.stringify(config);
    if (!composer || composer.key !== key) composer = buildComposer(config);
    syncComposer();
    return composer.root;
  }

  async function loadAskConfig() {
    try {
      askConfig = await readJson(await fetch(ASK_CONFIG_URL));
    } catch (err) {
      console.error(err);
      askConfig = null;
    }
  }

  function drawDock() {
    const state = current;
    dock.textContent = "";
    if (!state || state.stage === "no_profile") return;
    for (const reply of state.quick_replies) {
      dock.append(
        dockButton(reply.label, "pa-btn--primary", () => {
          pickerOpen = false;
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
    const asked = state.stage === "agreed" && askConfig && askConfig.enabled;
    if (asked) dock.append(composerFor(askConfig));
    if (!canStart(state)) return;
    const quiet = asked ? "pa-btn--quiet" : "";
    dock.append(
      dockButton(failed ? "Send another photo" : "Send a photo", asked ? quiet : "pa-btn--primary", () => photoInput.click()),
    );
    const tiles = samples.filter((tile) => tile.has_fixture);
    if (tiles.length === 0) return;
    dock.append(
      dockButton("Use a sample prescription", quiet, () => {
        pickerOpen = !pickerOpen;
        drawDock();
      }),
    );
    if (!pickerOpen) return;
    for (const tile of tiles) {
      dock.append(
        dockButton("Use sample: " + tile.label, "pa-btn--sample " + quiet, () => {
          pickerOpen = false;
          failed = false;
          post("/api/chat/sample/" + encodeURIComponent(tile.id));
        }),
      );
    }
  }

  // ---- drawing the state --------------------------------------------------

  function draw(state) {
    if (state.stage === "no_profile") {
      clearThread();
      threadRx = null;
      thread.append(node("p", "pa-note", "Nadi is not set up yet. Please ask your family to register you first."));
      const link = node("a", "pa-link", "Family: open setup");
      link.href = "/setup";
      thread.append(link);
      current = state;
      drawDock();
      return;
    }
    document.documentElement.lang = state.patient.language;
    greeting = state.messages.find((m) => m.id === "greeting") || greeting;
    const wasNoProfile = current === null || current.stage === "no_profile";
    // A photo being read, or one that could not be read, is not a saved chat yet: a refresh that still shows the
    // older prescription (or none) must not wipe the thread.
    const localOwns = (reading || failed) && state.prescription_id !== threadRx;
    if (!localOwns) {
      if (wasNoProfile || state.prescription_id !== threadRx) startThread(state.prescription_id);
      for (const message of state.messages) addMessage(message);
      if (!reading) removeStatus();
      thread.scrollTop = thread.scrollHeight;
    }
    current = state;
    drawDock();
  }

  async function refresh() {
    try {
      const state = await readJson(await fetch("/api/app/state"));
      if (state.stage === "agreed") await loadAskConfig();
      else askConfig = null;
      draw(state);
    } catch (err) {
      console.error(err);
    }
  }

  // ---- a photo ------------------------------------------------------------

  function poll(rxId, token) {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => {
      if (token !== pollToken) return;
      try {
        const res = await fetch("/api/chat/" + encodeURIComponent(rxId) + "/extraction");
        if (token !== pollToken) return;
        const body = await readJson(res);
        if (body.state === "running") {
          showStatus(body.elapsed_s);
          poll(rxId, token);
          return;
        }
        pollToken += 1; // settled: nothing left to poll
        reading = null;
        removeStatus();
        if (body.chat && body.chat.stage === "failed") {
          failed = true;
          for (const line of body.chat.messages) addLocalLine(line);
          drawDock();
          return;
        }
        failed = false;
        await refresh();
      } catch (err) {
        console.error(err);
        poll(rxId, token);
      }
    }, POLL_MS);
  }

  function beginReading(rxId) {
    failed = false;
    pickerOpen = false;
    reading = { rxId };
    pollToken += 1;
    showStatus(0);
    poll(rxId, pollToken);
    drawDock();
  }

  async function sendPhoto(file) {
    if (busy || !file) return;
    setBusy(true);
    pollToken += 1;
    try {
      const form = new FormData();
      form.append("photo", file, file.name || "prescription.jpg");
      const res = await fetch(UPLOAD_URL, { method: "POST", body: form });
      if (!res.ok) {
        const problem = await res.json().catch(() => null);
        addLocalNadi(
          problem && typeof problem.detail === "string" ? problem.detail : "I could not send that photo. Please try again.",
        );
        return;
      }
      const chat = await res.json();
      if (chat.stage === "reading") {
        startThread(chat.prescription_id);
        addPhotoBubble(file, chat.prescription_id);
        beginReading(chat.prescription_id);
      } else if (chat.stage === "empty" && chat.prescription_id === null) {
        for (const line of chat.messages) addLocalLine(line); // no key: Nadi says so and the dock stays as it is
      } else {
        await refresh(); // an exact recorded sample opened in the chat
      }
    } catch (err) {
      console.error(err);
      addLocalNadi("I could not send that photo. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  photoInput.addEventListener("change", () => {
    const file = photoInput.files && photoInput.files[0];
    photoInput.value = ""; // choosing the same photo again must still fire
    sendPhoto(file);
  });

  // After a reload the reading may still be running (or have failed): pick it up where it is.
  async function resume() {
    try {
      const res = await fetch("/api/rx/active");
      if (res.status !== 200) return;
      const active = await res.json();
      if (active && (active.status === "extracting" || active.status === "failed") && active.prescription_id) {
        beginReading(active.prescription_id);
      }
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

  // The setup call rings full screen on top of the thread; when it closes the thread shows how it ended.
  mountCallOverlay(document.getElementById("pa-overlay"), { onRing: silence, onCallEnded: refresh });
  mountDemoMenu(document.getElementById("pa-header"), { onChange: refresh });

  for (const type of REFRESH_EVENTS) onEvent(type, refresh);
  onReconnect(refresh);
  loadSamples()
    .then(refresh)
    .then(() => {
      if (current && current.stage === "empty") resume();
    });
  return { refresh, silence };
}

mountPatientApp();
