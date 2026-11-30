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
const UPLOAD_URL = "/api/chat/upload?surface=app"; // surface=app: the doubts are asked on the setup call
const POLL_MS = 2500; // the photo is read in the background: ask every 2-3 s
const WORKING_LABEL = "Reading your prescription…";
const SPEAKABLE_KINDS = ["text", "plan", "invite"];
const HEARABLE_KINDS = [...SPEAKABLE_KINDS, "answer", "warning"]; // answers are spoken by the browser voice, never a file
const ASK_URL = "/api/app/ask";
const ASK_VOICE_URL = "/api/app/ask-voice";
const ASK_CONFIG_URL = "/api/app/ask-config";
const VOICE_HINT = "Voice needs localhost or HTTPS — type or tap instead";
const ASK_FAILED = "Sorry, I could not answer that. Please try again.";
const BUSY_FALLBACK = "Please finish the prescription we are on first.";
const TYPED_URL = "/api/chat/typed?surface=app";
// Noto Sans as in the design files. It is requested after the page is up and never waited for: offline, the page
// keeps the system fonts its stylesheet falls back to.
const FONT_URL = "https://fonts.googleapis.com/css2?family=Noto+Sans:wght@400;600;700&display=swap";
const SVG_NS = "http://www.w3.org/2000/svg";

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}

function loadFont() {
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = FONT_URL;
  document.head.append(link);
}

// A small drawn icon (the camera and the mic), built with createElementNS from fixed shapes, never from a string.
function icon(size, shapes) {
  const svg = document.createElementNS(SVG_NS, "svg");
  const attrs = {
    "aria-hidden": "true",
    width: String(size),
    height: String(size),
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "2",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
  };
  for (const [name, value] of Object.entries(attrs)) svg.setAttribute(name, value);
  for (const [tag, props] of shapes) {
    const shape = document.createElementNS(SVG_NS, tag);
    for (const [name, value] of Object.entries(props)) shape.setAttribute(name, value);
    svg.append(shape);
  }
  return svg;
}

const CAMERA_SHAPES = [
  ["path", { d: "M4 8h3l2-3h6l2 3h3v11H4z" }],
  ["circle", { cx: "12", cy: "13", r: "3.5" }],
];
const MIC_SHAPES = [
  ["rect", { x: "9", y: "3", width: "6", height: "11", rx: "3" }],
  ["path", { d: "M5 11a7 7 0 0 0 14 0" }],
  ["path", { d: "M12 18v3" }],
];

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

  // The composer: a camera, a text box and a held mic, drawn from the first moment (quick task quick-chat-home); the plan
  // chips of D-07 join them once a plan is saved.
  let askConfig = null; // the last GET /api/app/ask-config
  let bar = null; // {root, input, cam, mic, tick}: built once, so a half-typed message survives every redraw
  let asking = false; // a message is being answered: every composer control waits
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

  // `quiet` draws the bubble without speaking it: a line that was already read out once, shown again in a rebuilt thread.
  function addMessage(message, quiet) {
    if (seen.has(message.id)) return;
    seen.add(message.id);
    thread.append(bubble(message));
    if (!quiet && message.who === "nadi" && SPEAKABLE_KINDS.includes(message.kind)) {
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
    const row = node("div", "pa-msg pa-msg--me pa-msg--photo");
    const img = node("img", "pa-photo");
    img.alt = "The prescription photo you sent";
    photoUrl = URL.createObjectURL(file);
    img.src = photoUrl;
    row.append(img);
    seen.add(rxId + ":sent");
    thread.append(row);
  }

  // A thread is rebuilt whenever a prescription (a sample, a photo) replaces the one shown, so the greeting is drawn again
  // as the same first message. It is read out only at the start of a conversation (no prescription yet): once a prescription
  // has been sent it is never spoken again (quick-confident: the user heard it repeated after each upload).
  function startThread(rxId) {
    clearThread();
    threadRx = rxId;
    if (greeting) addMessage(greeting, rxId !== null);
  }

  // ---- the dock -----------------------------------------------------------

  // A tap reply: a 52 px chip. `quiet` is for the sample picker, which is for judges and not the main way in.
  function chip(label, quiet, onClick) {
    const b = node("button", "pa-chip" + (quiet ? " pa-chip--quiet" : ""), label);
    b.type = "button";
    b.disabled = busy || asking;
    b.addEventListener("click", onClick);
    return b;
  }

  function setBusy(value) {
    busy = value;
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

  // ---- the composer: talk to Nadi, ask about the plan --------------------------------------

  function syncComposer() {
    const off = busy || asking;
    for (const b of dock.querySelectorAll(".pa-chip")) b.disabled = off;
    if (!bar) return;
    bar.input.disabled = off;
    bar.cam.disabled = off || !(current && canStart(current));
    bar.mic.disabled = off || micLocked || !canRecord();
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

  function patientLang() {
    return (current && current.patient && current.patient.language) || (askConfig && askConfig.lang) || "en";
  }

  // The answer: a Nadi bubble with an honest note, spoken by the browser voice. Nothing is stored; a reload clears it.
  async function showAnswer(body) {
    const config = askConfig || {};
    const note = body.kind === "plan" ? config.note_plan : body.kind === "model" ? config.note_model : null;
    const kind = body.kind === "warning" ? "warning" : "answer";
    const lang = body.lang || patientLang();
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

  // A line of medicine names (typed, or heard and written out): the existing typed flow starts the prescription, but only
  // where a new one may start. Anything else it says (a refusal sentence) is shown as Nadi's bubble.
  async function sendMedicines(text) {
    if (!current || !canStart(current)) {
      localBubble("nadi", "answer", (askConfig && askConfig.busy) || BUSY_FALLBACK, patientLang());
      return;
    }
    const res = await fetch(TYPED_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    if (res.status === 422) {
      const problem = await res.json().catch(() => null);
      localBubble("nadi", "answer", problem && typeof problem.detail === "string" ? problem.detail : ASK_FAILED, patientLang());
      return;
    }
    if (!res.ok) throw new Error("typed " + res.status);
    pickerOpen = false;
    failed = false;
    await refresh(); // the new prescription's thread starts with the sender's typed line
  }

  async function settleAsk(send, typed) {
    if (asking) return;
    asking = true;
    syncComposer();
    const thinking = showThinking();
    try {
      const body = await send();
      thinking.remove();
      if (body.heard) localBubble("sender", "text", body.heard, body.lang);
      if (body.kind === "medicines") await sendMedicines(typed || body.heard || "");
      else if (body.kind !== "handled") await showAnswer(body);
    } catch (err) {
      console.error(err);
      thinking.remove();
      localBubble("nadi", "answer", ASK_FAILED, patientLang());
    } finally {
      asking = false;
      syncComposer();
    }
  }

  // Before a plan is saved the server answers small talk (hi, the doctor) or says "medicines"; after it, questions
  // about the plan. Both are the same route.
  function askQuestion(text) {
    const question = (text || "").trim();
    if (!question || asking) return;
    localBubble("sender", "text", question, patientLang());
    return settleAsk(async () => {
      const res = await fetch(ASK_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: question }),
      });
      if (!res.ok) throw new Error("ask " + res.status);
      return res.json();
    }, question);
  }

  // While Nadi is asking about a medicine, typed words are the answer to that question (the existing chat answer route).
  function answerDoubt(text) {
    if (!text || asking || !current) return;
    localBubble("sender", "text", text, patientLang());
    return settleAsk(async () => {
      const res = await fetch("/api/chat/" + current.prescription_id + "/answer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ type: "text", value: text, expected_version: current.version }),
      });
      if (!res.ok && res.status !== 409) throw new Error("answer " + res.status);
      await refresh(); // a 409 means the page was stale: the refresh is the whole answer
      return { kind: "handled" };
    });
  }

  function submitText(raw) {
    const text = (raw || "").trim();
    if (!text || asking || busy) return;
    if (current && current.stage === "doubts") return answerDoubt(text);
    return askQuestion(text);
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

  // The composer row, built once: camera, text box, hold-to-talk mic (Main.dc.html: 56, 56 and 64 px).
  function buildBar() {
    const root = node("div", "pa-composer");
    const tick = node("p", "pa-tick", "");
    tick.setAttribute("aria-live", "off");
    const row = node("div", "pa-bar");

    const cam = node("button", "pa-cam");
    cam.type = "button";
    cam.setAttribute("aria-label", "Send a photo");
    cam.append(icon(28, CAMERA_SHAPES));
    cam.addEventListener("click", () => photoInput.click());

    const form = node("form", "pa-ask");
    const input = node("input");
    input.type = "text";
    input.autocomplete = "off";
    input.enterKeyHint = "send";
    form.append(input);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const text = input.value;
      if (!text.trim() || asking || busy) return;
      input.value = "";
      submitText(text);
    });

    const mic = node("button", "pa-micbtn");
    mic.type = "button";
    mic.setAttribute("aria-label", "Hold to talk");
    mic.append(icon(30, MIC_SHAPES));
    if (canRecord()) {
      holdToTalk(mic, {
        maxMs: 15000,
        onTick: (remaining) => {
          tick.textContent = remaining == null ? "" : "Recording… " + Math.ceil(remaining / 1000) + " s left";
        },
        onLabel: (text) => mic.setAttribute("aria-label", text),
        onAudio: (recorded) => askByVoice(recorded),
        onError: (message) => localBubble("nadi", "answer", message, patientLang()),
      });
    }
    row.append(cam, form, mic);
    root.append(tick, row);
    if (!canRecord()) root.append(node("p", "hint", VOICE_HINT));
    return { root, input, cam, mic, tick };
  }

  // The same composer element is reused on every dock redraw, so a half-typed message survives a refresh.
  function composerRoot() {
    if (!bar) bar = buildBar();
    const config = askConfig || {};
    const planned = config.enabled && current && current.stage === "agreed";
    const hint = planned ? config.hint : config.type_hint || "Type a message";
    bar.input.placeholder = hint;
    bar.input.setAttribute("aria-label", hint);
    bar.input.maxLength = config.max_chars || 300;
    return bar.root;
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
    const chips = node("div", "pa-chips");
    for (const reply of state.quick_replies) {
      chips.append(
        chip(reply.label, false, () => {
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
    if (state.stage === "agreed" && askConfig && askConfig.enabled) {
      for (const suggestion of askConfig.chips) chips.append(chip(suggestion.label, false, () => askQuestion(suggestion.text)));
    }
    const tiles = canStart(state) ? samples.filter((tile) => tile.has_fixture) : [];
    if (tiles.length > 0) {
      chips.append(
        chip("Use a sample prescription", true, () => {
          pickerOpen = !pickerOpen;
          drawDock();
        }),
      );
      if (pickerOpen) {
        for (const tile of tiles) {
          chips.append(
            chip("Use sample: " + tile.label, true, () => {
              pickerOpen = false;
              failed = false;
              post("/api/chat/sample/" + encodeURIComponent(tile.id) + "?surface=app");
            }),
          );
        }
      }
    }
    if (chips.children.length > 0) dock.append(chips);
    dock.append(composerRoot());
    syncComposer();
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

  // Only the newest refresh draws: the events, a tap and a finished reading each start one, and an older answer that lands
  // after a newer one would rebuild the thread from a stale state (and read the greeting out again). A stale refresh still
  // resolves only once the newest one has drawn, so `refresh().then(...)` always sees the drawn state.
  let refreshSeq = 0;
  let newestRefresh = null;
  async function load(ticket) {
    try {
      const state = await readJson(await fetch("/api/app/state"));
      if (ticket !== refreshSeq) return;
      if (state.stage === "no_profile") askConfig = null;
      else await loadAskConfig();
      if (ticket !== refreshSeq) return;
      draw(state);
    } catch (err) {
      console.error(err);
    }
  }

  function refresh() {
    const run = load(++refreshSeq);
    newestRefresh = run;
    return run.then(() => (newestRefresh === run ? undefined : newestRefresh));
  }

  // ---- a photo ------------------------------------------------------------

  function poll(rxId, token) {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => {
      if (token !== pollToken) return;
      try {
        const res = await fetch("/api/chat/" + encodeURIComponent(rxId) + "/extraction?surface=app");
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

loadFont();
mountPatientApp();
