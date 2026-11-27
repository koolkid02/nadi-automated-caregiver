// The patient's simulated phone (D-05): a call card, not a drawn phone.
// States: idle -> ringing -> active -> ended -> idle. The server decides what Nadi
// says; this module only shows captions and speaks them.
// DOM is built with createElement/textContent only.
import { onEvent, onReconnect } from "./sse.js";

const LANGUAGE_NAMES = { en: "English", hi: "Hindi" };
const SPEECH_LANG = { en: "en-IN", hi: "hi-IN" };
const IDLE_AFTER_MS = 4000;
const VOICE_WAIT_MS = 1500;
// A silent 0.1 s WAV. Playing it inside the Answer tap unlocks audio for later playback.
const SILENT_WAV =
  "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=";

let root = null;
let current = null; // { id, state } of the call shown on this screen
let idleTimer = null;
let patientDetail = "";
let audioEl = null;
let showPhoneHint = false;

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}

function button(label, className, onClick) {
  const b = node("button", "btn " + className, label);
  b.type = "button";
  b.addEventListener("click", onClick);
  return b;
}

// ---- audio ---------------------------------------------------------------

// Must run synchronously inside the click handler: the tap is the user gesture
// browsers require before they allow any later playback.
function unlockAudio() {
  try {
    if ("speechSynthesis" in window) window.speechSynthesis.speak(new SpeechSynthesisUtterance(""));
  } catch (err) {
    console.error(err);
  }
  try {
    if (!audioEl) audioEl = new Audio(SILENT_WAV);
    audioEl.muted = true;
    const p = audioEl.play();
    if (p && p.catch) p.catch(() => {});
    audioEl.pause();
    audioEl.muted = false;
  } catch (err) {
    console.error(err);
  }
}

function findVoice(lang) {
  const voices = window.speechSynthesis.getVoices();
  return voices.find((v) => v.lang.toLowerCase().startsWith(lang)) || null;
}

// Voices load asynchronously; wait up to 1.5 s for them. Never a hardcoded voice name.
function voiceFor(lang) {
  return new Promise((resolve) => {
    if (!("speechSynthesis" in window)) return resolve(null);
    const now = findVoice(lang);
    if (now) return resolve(now);
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      window.speechSynthesis.removeEventListener("voiceschanged", onChange);
      resolve(findVoice(lang));
    };
    const onChange = () => {
      if (findVoice(lang)) finish();
    };
    window.speechSynthesis.addEventListener("voiceschanged", onChange);
    setTimeout(finish, VOICE_WAIT_MS);
  });
}

// Speaks one say item. Returns true if it was spoken, false if only the caption shows.
async function speak(say) {
  if (say.audio_url) {
    try {
      if (!audioEl) audioEl = new Audio();
      audioEl.src = say.audio_url;
      await audioEl.play();
      return true;
    } catch (err) {
      console.error(err);
    }
  }
  const voice = await voiceFor(say.lang);
  if (!voice) return false;
  const u = new SpeechSynthesisUtterance(say.text);
  u.voice = voice;
  u.lang = voice.lang || SPEECH_LANG[say.lang] || say.lang;
  window.speechSynthesis.speak(u);
  return true;
}

// Adds a caption for each say item and speaks it; shows a notice when no voice exists.
async function showAndSpeak(container, says) {
  for (const say of says) {
    const caption = node("p", "caption", say.text);
    caption.lang = say.lang;
    container.append(caption);
  }
  for (const say of says) {
    const spoken = await speak(say);
    if (!spoken) {
      const name = LANGUAGE_NAMES[say.lang] || say.lang;
      container.append(node("p", "hint", "No " + name + " voice on this device — showing the words instead"));
      break;
    }
  }
}

// ---- rendering -----------------------------------------------------------

function clearIdleTimer() {
  if (idleTimer) clearTimeout(idleTimer);
  idleTimer = null;
}

function setCard(className) {
  clearIdleTimer();
  root.textContent = "";
  const card = node("div", className);
  card.id = "call-card";
  root.append(card);
  return card;
}

function renderIdle() {
  current = null;
  const card = setCard("call-card");
  card.append(node("h2", "", "Patient's phone"));
  card.append(node("p", "call-card__status", "No call right now"));
  const detail = node("p", "muted", patientDetail);
  detail.id = "call-detail";
  card.append(detail);
  if (showPhoneHint) root.append(node("p", "hint", "This is the patient's phone. Calls ring here."));
}

function idleLater() {
  clearIdleTimer();
  idleTimer = setTimeout(renderIdle, IDLE_AFTER_MS);
}

function renderRinging(call) {
  current = { id: call.id, state: "ringing" };
  const card = setCard("call-card call-card--ringing");
  card.append(node("h2", "", "Nadi is calling…"));
  const buttons = node("div", "quick-replies");
  const answer = button("Answer", "btn--primary", () => onAnswer(call, answer, card));
  const decline = button("Decline", "btn--ghost", () => onDecline(call));
  buttons.append(answer, decline);
  card.append(buttons);
}

function renderEnded(text) {
  current = null;
  const card = setCard("call-card");
  card.append(node("h2", "", "Patient's phone"));
  card.append(node("p", "call-card__status", text));
  idleLater();
}

async function renderActive(call, turn) {
  current = { id: call.id, state: "active" };
  const card = setCard("call-card");
  card.append(node("h2", "", "In a call with Nadi"));
  const lines = node("div", "");
  card.append(lines);
  const replies = node("div", "quick-replies");
  for (const label of turn.quick_replies) {
    replies.append(button(label, "btn--primary", () => onReply(call, label, card, lines, replies)));
  }
  card.append(replies);
  await showAndSpeak(lines, turn.say);
}

// ---- actions -------------------------------------------------------------

async function onAnswer(call, answerBtn, card) {
  unlockAudio(); // synchronously, before the await
  answerBtn.disabled = true;
  try {
    const res = await fetch("/api/calls/" + call.id + "/answer", { method: "POST" });
    if (res.status === 409) {
      renderEnded("Answered on another screen");
      return;
    }
    if (!res.ok) throw new Error("answer " + res.status);
    await renderActive(call, await res.json());
  } catch (err) {
    console.error(err);
    answerBtn.disabled = false;
    card.append(node("p", "notice", "Could not answer. Try again."));
  }
}

async function onDecline(call) {
  try {
    await fetch("/api/calls/" + call.id + "/decline", { method: "POST" });
    renderEnded("Call ended");
  } catch (err) {
    console.error(err);
  }
}

async function onReply(call, value, card, lines, replies) {
  for (const b of replies.querySelectorAll("button")) b.disabled = true;
  try {
    const res = await fetch("/api/calls/" + call.id + "/reply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ type: "choice", value }),
    });
    if (!res.ok) throw new Error("reply " + res.status);
    const turn = await res.json();
    current = { id: call.id, state: "ended" };
    replies.remove();
    const rec = turn.received;
    const note = rec ? rec.note + (rec.text ? ": " + rec.text : "") : "Reply received";
    lines.append(node("p", "call-card__status", note));
    await showAndSpeak(lines, turn.say);
    idleLater();
  } catch (err) {
    console.error(err);
    for (const b of replies.querySelectorAll("button")) b.disabled = false;
    card.append(node("p", "notice", "Could not send the reply. Try again."));
  }
}

// ---- server sync ---------------------------------------------------------

async function syncState() {
  try {
    const res = await fetch("/api/phone/state");
    if (!res.ok) throw new Error("state " + res.status);
    const { call } = await res.json();
    if (!call) {
      if (current && current.state !== "ended") renderIdle();
      return;
    }
    if (current && current.id === call.id && current.state === call.state) return;
    if (call.state === "ringing") renderRinging(call);
    else if (call.turn) await renderActive(call, call.turn);
  } catch (err) {
    console.error(err);
  }
}

function onCallEnded(data) {
  if (!current || current.id !== data.call_id) return;
  if (current.state === "ended") return; // this screen already finished it
  if (current.state === "active" && data.outcome === "replied") return;
  renderEnded(data.outcome === "no_answer" ? "Missed call" : "Call ended");
}

export function mountPhone(el, { fullScreen = false } = {}) {
  root = el;
  patientDetail = "";
  showPhoneHint = fullScreen;
  renderIdle();

  fetch("/api/patient")
    .then((r) => r.json())
    .then((data) => {
      const p = data.patient;
      patientDetail = p
        ? "Calls go to " + p.name + " in " + (LANGUAGE_NAMES[p.language] || p.language)
        : "Save a patient profile to receive calls";
    })
    .catch((err) => {
      patientDetail = "Save a patient profile to receive calls";
      console.error(err);
    })
    .finally(() => {
      const detail = document.getElementById("call-detail");
      if (detail) detail.textContent = patientDetail;
    });

  onEvent("call.incoming", (data) => {
    renderRinging({ id: data.call_id, language: data.language, slot_label: data.slot_label });
  });
  onEvent("call.ended", onCallEnded);
  onEvent("calls.reset", renderIdle);
  onReconnect(syncState);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") syncState();
  });
}
