// /phone: the patient's SIMULATED phone. Lock screen, incoming call (with a synthesized ringtone), the call, the end screen,
// and, outside the frame, the Demo controls. Nothing here places a real call; the doorbell is /api/events and the call
// runs on the existing call routes (see phone_call.js). DOM is built with el()/textContent only.
import { el, formatIsoTime } from "./cg_common.js";
import { onEvent, onReconnect } from "./sse.js";
import { speak, unlockAudio } from "./voice_io.js";
import { enableSound, soundReady, soundWasEnabled, startRing, stopRing } from "./phone_audio.js";
import { startCall } from "./phone_call.js";
import { outcomeLine, pickLang, subject, t } from "./phone_text.js";
import { appendEmergencyDemo, mountEmergencyStrip } from "./phone_emergency.js";

const KINDS = ["dose", "setup", "test", "emergency", "inbound"];
const DIAL_BEAT_MS = 1200; // the simulated line rings this long before Nadi picks up
const SERVER_ENDS = ["abandoned", "no_answer", "declined"]; // outcomes the phone did not cause itself on an active call
const ENDED_AUTO_MS = 20000;
const RING_POLL_MS = 3000;
const HOME_REFRESH_MS = 30000;

const screen = document.getElementById("ph-screen");
const gate = document.getElementById("ph-gate");
const demo = document.getElementById("ph-demo");

let lang = "en";
let mode = "lock"; // lock | ring | call | ended
let home = null;
let clockOffsetMs = 0; // app clock minus the browser clock, from /api/phone/home
let ringing = null; // {id, kind, language, slot_label, medicines}
let session = null; // the running call (phone_call.js)
let ringPoll = null;
let endedTimer = null;
let clockTimer = null;
let homeTimer = null;
let demoView = null; // the Demo controls' own elements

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

function appNow() {
  return new Date(Date.now() + clockOffsetMs);
}

function istParts(date) {
  const fmt = (opts) => new Intl.DateTimeFormat(lang === "hi" ? "hi-IN" : "en-IN", { timeZone: "Asia/Kolkata", ...opts }).format(date);
  const time = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "numeric", minute: "2-digit", hour12: true })
    .format(date)
    .replace(/\s?[ap]m/i, "");
  return { time, date: fmt({ weekday: "short", day: "numeric", month: "short" }) };
}

// ---- the Tap to enable sound gate ------------------------------------------------------------------------------------

function refreshGate() {
  gate.hidden = soundReady() || soundWasEnabled();
}

function turnOnSound() {
  enableSound();
  unlockAudio();
  setTimeout(refreshGate, 250);
}

gate.addEventListener("click", turnOnSound);
// Any first tap on the page counts: the Ring now button is itself the gesture browsers want.
document.addEventListener("pointerdown", turnOnSound, { once: true });
document.addEventListener("keydown", turnOnSound, { once: true });

// ---- screens ---------------------------------------------------------------------------------------------------------

function setMode(next) {
  mode = next;
  screen.dataset.mode = next;
  gate.textContent = t(lang, "enableSound");
}

function stopTimers() {
  if (endedTimer) clearTimeout(endedTimer);
  if (ringPoll) clearInterval(ringPoll);
  endedTimer = null;
  ringPoll = null;
}

function notificationBody(note) {
  const info = { kind: note.kind, slot_label: note.slot_label, medicines: note.medicines };
  if (note.missed) return subject(lang, info);
  return note.kind === "dose" ? subject(lang, info) + " - " + outcomeLine(lang, note.outcome) : outcomeLine(lang, note.outcome);
}

function noteCard(note) {
  const card = el("article", "ph-note");
  const top = el("div", "ph-note-top");
  top.append(el("span", "", "Nadi"), el("span", "", formatIsoTime(note.at_iso)));
  const title = note.missed ? t(lang, "missedTitle") : note.kind === "dose" ? t(lang, "reminder") : t(lang, "callFrom");
  card.append(top, el("h3", "ph-note-title", title), el("p", "ph-note-body", notificationBody(note)));
  if (note.missed) {
    const back = el("button", "ph-callback", t(lang, "callBack"), { type: "button" });
    back.addEventListener("click", () => ringNow());
    card.append(back);
  }
  return card;
}

function renderLock() {
  stopRing();
  stopTimers();
  session = null;
  ringing = null;
  setMode("lock");
  const clockEl = el("div", "ph-clock", "", { "aria-label": "Time" });
  const dateEl = el("div", "ph-date");
  const stack = el("section", "ph-stack", null, { "aria-label": "Notifications" });
  const notes = (home && home.notifications) || [];
  if (notes.length) for (const note of notes) stack.append(noteCard(note));
  else stack.append(el("p", "ph-empty", t(lang, "noNotes")));
  const foot = el("p", "ph-foot", "Nadi - " + t(lang, "simulated"));
  const top = el("div", "ph-lock-top");
  top.append(dateEl, clockEl);
  // The patient calls Nadi (simulated: no real call is placed).
  const dial = el("button", "ph-dial", null, { type: "button" });
  dial.append(el("span", "ph-dial-ico", "☎", { "aria-hidden": "true" }), el("span", "ph-dial-word", t(lang, "callNadi")), el("span", "ph-dial-sub", t(lang, "callNadiSub")));
  dial.addEventListener("click", dialNadi);
  screen.replaceChildren(top, stack, dial, foot);
  const paint = () => {
    const parts = istParts(appNow());
    clockEl.textContent = parts.time;
    dateEl.textContent = parts.date;
  };
  paint();
  if (clockTimer) clearInterval(clockTimer);
  clockTimer = setInterval(() => (mode === "lock" ? paint() : null), 1000);
}

function avatar() {
  const wrap = el("div", "ph-avatar", null, { "aria-hidden": "true" });
  wrap.append(el("span", "ph-ring ph-ring--a"), el("span", "ph-ring ph-ring--b"), el("span", "ph-avatar-n", "N"));
  return wrap;
}

function roundButton(kind, word, onClick) {
  const wrap = el("div", "ph-action");
  const b = el("button", "ph-round ph-round--" + kind, null, { type: "button", "aria-label": word });
  b.append(el("span", "ph-round-ico", kind === "accept" ? "☎" : "✕"));
  b.addEventListener("click", onClick);
  wrap.append(b, el("span", "ph-action-word", word));
  return { wrap, b };
}

async function ring(data) {
  if (!KINDS.includes(data.kind) || mode === "call" || (ringing && ringing.id === data.id)) return;
  stopTimers();
  const info = await getJson("/api/phone/call-info/" + data.id);
  if (mode === "call" || !info.ok || info.data.state !== "ringing") return;
  ringing = { ...data, ...info.data };
  lang = pickLang(ringing.language || lang);
  setMode("ring");
  const card = el("div", "ph-ringcard");
  card.setAttribute("role", "dialog");
  card.setAttribute("aria-label", t(lang, "calling"));
  const decline = roundButton("decline", t(lang, "decline"), () => onDecline(ringing));
  const accept = roundButton("accept", t(lang, "accept"), () => onAccept(ringing, accept.b));
  const actions = el("div", "ph-actions");
  actions.append(decline.wrap, accept.wrap);
  const shaker = el("div", "ph-shake");
  shaker.append(avatar(), el("h1", "ph-caller", "Nadi"), el("p", "ph-label", t(lang, "assistant")));
  const about = el("p", "ph-about", subject(lang, ringing));
  about.lang = lang;
  card.append(el("p", "ph-kicker", t(lang, "calling")), shaker, about, actions);
  screen.replaceChildren(card);
  accept.b.focus();
  startRing();
  ringPoll = setInterval(sync, RING_POLL_MS); // a ring the server ended is dropped even if the doorbell was missed
}

async function onDecline(call) {
  stopRing();
  await getJson("/api/calls/" + call.id + "/decline", { method: "POST" });
  await goLock();
}

async function onAccept(call, button) {
  unlockAudio(); // synchronously, before any await: this tap is the user gesture browsers require
  turnOnSound();
  button.disabled = true;
  const res = await getJson("/api/calls/" + call.id + "/answer", { method: "POST" });
  if (res.status === 409) {
    stopRing();
    await goLock();
    return;
  }
  if (!res.ok) {
    button.disabled = false;
    return;
  }
  stopRing();
  beginCall(call, res.data);
}

function beginCall(call, turn) {
  stopTimers();
  setMode("call");
  const host = el("div", "ph-call");
  screen.replaceChildren(host);
  ringing = null;
  session = startCall({
    root: host,
    call: { id: call.id, kind: call.kind, slot_label: call.slot_label },
    turn,
    lang: pickLang(call.language || lang),
    onEnded: (outcome, seconds) => renderEnded(call, outcome, seconds),
    hooks: { demo: paintDemoReplies, home: goLock },
  });
}

function renderEnded(call, outcome, seconds) {
  stopTimers();
  session = null;
  setMode("ended");
  const mm = String(Math.floor(seconds / 60)).padStart(2, "0") + ":" + String(seconds % 60).padStart(2, "0");
  const done = el("button", "ph-done", t(lang, "done"), { type: "button" });
  done.addEventListener("click", goLock);
  const card = el("div", "ph-endcard");
  card.append(
    el("h2", "ph-ended-title", t(lang, "callEnded")),
    el("p", "ph-ended-time", mm),
    el("p", "ph-ended-line", outcomeLine(lang, outcome), { "aria-live": "polite", role: "status" }),
    done,
  );
  screen.replaceChildren(card);
  done.focus();
  endedTimer = setTimeout(goLock, ENDED_AUTO_MS);
}

// The patient presses Call Nadi: a short ring, Nadi picks up, then the call listens first (phone_call.js).
async function dialNadi() {
  if (mode !== "lock") return;
  unlockAudio(); // synchronously: this tap is the user gesture browsers require
  turnOnSound();
  stopTimers();
  setMode("call");
  const card = el("div", "ph-dialing");
  card.append(avatar(), el("h1", "ph-caller", "Nadi"), el("p", "ph-label", t(lang, "dialing")), el("p", "ph-label", t(lang, "simulatedCall")));
  screen.replaceChildren(card);
  await new Promise((resolve) => setTimeout(resolve, DIAL_BEAT_MS));
  const res = await getJson("/api/phone/call-nadi", { method: "POST" });
  if (!res.ok || !res.data) return goLock();
  if (!res.data.placed) {
    // busy, or calls are off: one fixed line, spoken and shown, then back to the lock screen
    const lines = res.data.say || [];
    const box = el("div", "ph-dialing");
    const words = el("div", "ph-bubble ph-bubble--nadi");
    const done = el("button", "ph-done", t(lang, "done"), { type: "button" });
    done.addEventListener("click", goLock);
    box.append(el("h2", "ph-ended-title", "Nadi"), words, done);
    screen.replaceChildren(box);
    done.focus();
    await speak(lines, words);
    endedTimer = setTimeout(goLock, ENDED_AUTO_MS);
    return;
  }
  const lang2 = pickLang(res.data.language || lang);
  beginCall({ id: res.data.call_id, kind: "inbound", slot_label: "inbound", language: lang2 }, { call_id: res.data.call_id, state: "active", say: [], expects: "reply", quick_replies: [], ended: false, options: [] });
}

async function goLock() {
  stopTimers();
  await refreshHome();
  renderLock();
}

// ---- data ------------------------------------------------------------------------------------------------------------

async function refreshHome() {
  const res = await getJson("/api/phone/home");
  if (!res.ok || !res.data) return;
  home = res.data;
  if (home.patient) lang = pickLang(home.patient.language);
  clockOffsetMs = Date.parse(home.clock.now_iso) - Date.now();
  paintDemo();
}

// What the server says the phone is doing: ringing, in a call, or nothing.
async function sync() {
  const res = await getJson("/api/phone/state");
  if (!res.ok) return;
  const call = res.data && res.data.call;
  if (!call) {
    if (mode === "ring") await goLock();
    return;
  }
  if (!KINDS.includes(call.kind)) return;
  if (call.state === "ringing" && mode !== "ring" && mode !== "call") await ring({ id: call.id, kind: call.kind, language: call.language, slot_label: call.slot_label });
  else if (call.state === "active" && mode !== "call" && call.turn) {
    stopRing();
    beginCall(call, call.turn);
  }
}

onEvent("call.incoming", (data) => {
  refreshHome();
  return ring({ id: data.call_id, kind: data.kind, language: data.language, slot_label: data.slot_label });
});
onEvent("call.ended", async (data) => {
  await refreshHome(); // the Demo controls follow every call
  if (mode === "ring" && ringing && ringing.id === data.call_id) await goLock(); // missed, declined or taken elsewhere
  else if (mode === "call" && session && session.callId === data.call_id && SERVER_ENDS.includes(data.outcome)) session.endedByServer(data.outcome);
  else if (mode === "lock") {
    await refreshHome();
    renderLock();
  }
});
onEvent("calls.reset", async () => {
  if (mode !== "call") await goLock();
});
onEvent("clock.changed", async () => {
  await refreshHome();
  if (mode === "lock") renderLock();
});
onReconnect(sync);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") sync();
});

// ---- Demo controls (outside the phone) -------------------------------------------------------------------------------

function demoButton(text, kind, onClick) {
  const b = el("button", "dm-btn dm-btn--" + kind, text, { type: "button" });
  b.addEventListener("click", onClick);
  return b;
}

async function ringNow() {
  demoView.ring.disabled = true;
  const res = await getJson("/api/demo/ring-now", { method: "POST" });
  demoView.result.textContent = (res.data && (res.data.message || (res.data.rang ? "Ringing." : ""))) || "That did not work. Try again.";
  await refreshHome();
  if (mode === "lock") renderLock();
}

async function nextCall() {
  demoView.next.disabled = true;
  const res = await getJson("/api/demo/next-call", { method: "POST" });
  demoView.result.textContent = (res.data && res.data.message) || "That did not work. Try again.";
  demoView.next.disabled = false;
  await refreshHome();
  if (mode === "lock") renderLock();
}

async function skip() {
  demoView.skip.disabled = true;
  const res = await getJson("/api/demo/skip", { method: "POST" });
  const rang = res.data && res.data.rang;
  demoView.result.textContent = rang ? "The clock moved 15 minutes and a call is ringing." : "The clock moved 15 minutes.";
  await refreshHome();
  if (mode === "lock") renderLock();
}

async function resetClock() {
  demoView.reset.disabled = true;
  const res = await getJson("/api/demo/reset-clock", { method: "POST" });
  demoView.result.textContent = res.ok ? "The demo clock is back to real time." : "That did not work. Try again.";
  demoView.reset.disabled = false;
  await refreshHome();
  if (mode === "lock") renderLock();
}

function buildDemo() {
  const box = el("details", "dm-panel", null, { open: "" });
  box.append(el("summary", "dm-title", "Demo controls"));
  const status = el("p", "dm-status", "", { "aria-live": "polite" });
  const ringBtn = demoButton("Ring now", "primary", ringNow);
  const skipBtn = demoButton("Skip 15 minutes", "secondary", skip);
  const clockBtn = demoButton("Show clock", "secondary", () => {
    clockLine.hidden = !clockLine.hidden;
    clockBtn.textContent = clockLine.hidden ? "Show clock" : "Hide clock";
    paintDemo();
  });
  const clockLine = el("p", "dm-clock", "");
  clockLine.hidden = true;
  const resetBtn = demoButton("Reset clock to real time", "secondary", resetClock);
  const nextBtn = demoButton("Next call", "secondary", nextCall);
  const inboundBtn = demoButton("Simulate patient calling Nadi", "secondary", dialNadi);
  const aheadHint = el("p", "dm-status dm-status--warn", "The demo clock is ahead of real time");
  aheadHint.hidden = true;
  const result = el("p", "dm-result", "", { "aria-live": "polite" });
  box.append(status, ringBtn, nextBtn, inboundBtn, skipBtn, clockBtn, clockLine, aheadHint, resetBtn, result);
  box.append(el("p", "dm-note", "These buttons only move the demo clock and start calls on this simulated phone."));
  appendEmergencyDemo(box, result);
  demo.replaceChildren(box);
  // "Demo replies": tap replies for a call with no microphone or no live speech-to-text. Hidden until a call needs it.
  const replies = el("details", "dm-replies", null, { open: "" });
  replies.hidden = true;
  replies.append(el("summary", "dm-replies-title", "Demo replies"), el("p", "dm-note", "Demo only: reply without a microphone"));
  const replyList = el("div", "dm-reply-list");
  const typedForm = el("form", "dm-typed");
  const typedBox = el("input", "dm-typed-box", null, { type: "text", maxlength: "300", "aria-label": "Type what the patient says", placeholder: "Type what the patient says" });
  const typedSend = el("button", "dm-btn dm-btn--secondary", "Send", { type: "submit" });
  typedForm.append(typedBox, typedSend);
  typedForm.hidden = true;
  replies.append(replyList, typedForm);
  box.append(replies);
  demoView = { next: nextBtn, replies, replyList, typedForm, typedBox, typedSend, status, ring: ringBtn, skip: skipBtn, clockLine, aheadHint, reset: resetBtn, result };
}

// Called by the running call on every turn. state is null when the call is over.
function paintDemoReplies(state) {
  if (!demoView) return;
  const { replies, replyList, typedForm, typedBox, typedSend } = demoView;
  replyList.replaceChildren();
  typedForm.hidden = true;
  typedForm.onsubmit = null;
  if (!state || !state.show || !(state.options.length || state.type)) {
    replies.hidden = true;
    return;
  }
  replies.hidden = false;
  if (state.type) {
    // a conversation (inbound call, welcome check-in): the patient's words can be typed when there is no microphone
    typedForm.hidden = false;
    typedSend.disabled = state.busy;
    typedForm.onsubmit = (event) => {
      event.preventDefault();
      const text = typedBox.value;
      typedBox.value = "";
      state.type(text);
    };
  }
  for (const option of state.options) {
    const b = demoButton(option.label, "secondary", () => state.send(option));
    b.disabled = state.busy;
    replyList.append(b);
  }
}

function paintDemo() {
  if (!demoView || !home) return;
  const plan = home.ring;
  demoView.status.textContent = plan.message;
  demoView.status.classList.toggle("dm-status--warn", plan.mode === "blocked" || plan.mode === "welcome");
  const labels = { dose: "Ring now", test: "Ring a test call", welcome: "Start the welcome call", blocked: "Ring now" };
  demoView.ring.textContent = labels[plan.mode] || "Ring now";
  demoView.ring.disabled = plan.mode === "blocked";
  demoView.skip.disabled = false;
  const c = home.clock;
  demoView.aheadHint.hidden = !(c.offset_seconds > 0);
  demoView.clockLine.textContent = "App clock: " + c.now_label + (c.offset_label ? " (" + c.offset_label + (c.offset_seconds > 0 ? " ahead of" : " from") + " real time)" : " (real time)");
}

// ---- start -----------------------------------------------------------------------------------------------------------

async function boot() {
  buildDemo();
  mountEmergencyStrip(document.querySelector(".ph-frame"));
  await refreshHome();
  gate.textContent = t(lang, "enableSound");
  refreshGate();
  renderLock();
  await sync();
  homeTimer = setInterval(async () => {
    if (mode === "lock") {
      await refreshHome();
      renderLock();
    }
  }, HOME_REFRESH_MS);
}

boot();
