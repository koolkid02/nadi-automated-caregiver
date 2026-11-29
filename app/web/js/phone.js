// The patient's simulated phone (D-05): a call card, not a drawn phone.
// States: idle -> ringing -> active -> ended -> idle. The server decides what Nadi
// says; this module only shows captions and speaks them.
// DOM is built with createElement/textContent only.
import { onEvent, onReconnect } from "./sse.js";
import { canRecord, startRecording } from "./recorder.js";
import { mountChat } from "./chat.js";

const LANGUAGE_NAMES = { en: "English", hi: "Hindi" };
const RINGING_TITLE = {
  setup: "Nadi is calling to set up your medicines…",
  dose: "Nadi is calling about your medicines…",
};
const SPEECH_LANG = { en: "en-IN", hi: "hi-IN" };
const IDLE_AFTER_MS = 4000;
const VOICE_WAIT_MS = 1500;
const MAX_RECORD_MS = 15000;
// A safety net so a line that never reports "ended" cannot keep the mic disabled forever.
const MAX_PLAY_MS = 30000;
const VOICE_HINT = "Voice needs localhost or HTTPS — tap a reply instead";
// A silent 0.1 s WAV. Playing it inside the Answer tap unlocks audio for later playback.
const SILENT_WAV =
  "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=";

let root = null; // the call slot
let chatSlot = null; // the chat, hidden while a call rings or is active
let chat = null;
let current = null; // { id, state, kind } of the call shown on this screen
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

// Plays one audio file to the end. Rejects if the file cannot be played.
function playUrl(url) {
  return new Promise((resolve, reject) => {
    if (!audioEl) audioEl = new Audio();
    const el = audioEl;
    let timer = null;
    const done = (err) => {
      clearTimeout(timer);
      el.removeEventListener("ended", onEnded);
      el.removeEventListener("error", onError);
      if (err) reject(err);
      else resolve();
    };
    const onEnded = () => done();
    const onError = () => done(new Error("audio error"));
    el.addEventListener("ended", onEnded);
    el.addEventListener("error", onError);
    timer = setTimeout(() => done(), MAX_PLAY_MS);
    el.src = url;
    const p = el.play();
    if (p && p.catch) p.catch((err) => done(err));
  });
}

// Speaks the browser voice to the end (or until the safety timeout).
function speakWithBrowserVoice(say, voice) {
  return new Promise((resolve) => {
    const u = new SpeechSynthesisUtterance(say.text);
    u.voice = voice;
    u.lang = voice.lang || SPEECH_LANG[say.lang] || say.lang;
    const timer = setTimeout(resolve, MAX_PLAY_MS);
    const finish = () => {
      clearTimeout(timer);
      resolve();
    };
    u.onend = finish;
    u.onerror = finish;
    window.speechSynthesis.speak(u);
  });
}

// Speaks one say item and waits for it to finish. Returns true if it was spoken,
// false if only the caption shows. Order (D-06): the Bulbul audio_url, else the browser voice.
async function speak(say) {
  if (say.audio_url) {
    try {
      await playUrl(say.audio_url);
      return true;
    } catch (err) {
      console.error(err);
    }
  }
  const voice = await voiceFor(say.lang);
  if (!voice) return false;
  await speakWithBrowserVoice(say, voice);
  return true;
}

// Stops whatever is being spoken (the patient tapped an answer while Nadi was still talking).
function stopSpeaking() {
  try {
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    if (audioEl) audioEl.pause();
  } catch (err) {
    console.error(err);
  }
}

// Adds a caption for each say item and speaks it; shows a notice when no voice exists.
async function showAndSpeak(container, says, stillCurrent = () => true) {
  for (const say of says) {
    const caption = node("p", "caption", say.text);
    caption.lang = say.lang;
    container.append(caption);
  }
  for (const say of says) {
    if (!stillCurrent()) break; // the patient tapped on: stop reading the old turn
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

function showChat(visible) {
  if (chatSlot) chatSlot.hidden = !visible;
  if (visible && chat) chat.refresh();
}

function renderIdle() {
  current = null;
  showChat(true);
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
  current = { id: call.id, state: "ringing", kind: call.kind };
  showChat(false);
  const card = setCard("call-card call-card--ringing");
  card.append(node("h2", "", RINGING_TITLE[call.kind] || "Nadi is calling…"));
  const buttons = node("div", "quick-replies");
  const answer = button("Answer", "btn--primary", () => onAnswer(call, answer, card));
  const decline = button("Decline", "btn--ghost", () => onDecline(call));
  buttons.append(answer, decline);
  card.append(buttons);
}

function renderEnded(text) {
  current = null;
  showChat(true);
  const card = setCard("call-card");
  card.append(node("h2", "", "Patient's phone"));
  card.append(node("p", "call-card__status", text));
  idleLater();
}

// The setup call: one button per option the server offers, quoting the state version it is answering, and the same
// hold-to-talk mic as the other calls (D-10): the audio goes to /setup-voice and taps always work. `heard` is what the
// patient said in the turn before, shown once.
async function renderActiveSetup(call, turn, heard = null) {
  current = { id: call.id, state: "active", kind: "setup" };
  showChat(false);
  const card = setCard("call-card");
  card.append(node("h2", "", "In a call with Nadi"));
  const lines = node("div", "");
  card.append(lines);
  if (heard) lines.append(node("p", "call-card__status", "You said: " + heard));
  const replies = node("div", "quick-replies");
  for (const option of turn.options || []) {
    replies.append(button(option.label, "btn--primary", () => onSetupReply(call, turn, option, card, lines, replies)));
  }
  let mic = null;
  if (canRecord()) {
    mic = node("button", "mic-btn", "Hold to talk");
    mic.type = "button";
    mic.disabled = true; // half-duplex: no recording while Nadi is speaking
    const countdown = node("span", "countdown", "");
    countdown.setAttribute("aria-live", "off");
    replies.append(mic, countdown);
    wireMic(call, mic, countdown, card, lines, replies, setupVoice(turn));
  } else {
    card.append(node("p", "hint", VOICE_HINT));
  }
  card.append(replies);
  const stillCurrent = () => current && current.id === call.id && current.state === "active" && current.turn === turn;
  current.turn = turn;
  await showAndSpeak(lines, turn.say, stillCurrent);
  if (mic && stillCurrent()) mic.disabled = false;
}

// What wireMic sends and does with the answer on the setup call: the recording goes to /setup-voice with the state
// version this turn is answering; the next turn (or the closing line) follows, with what was heard shown once.
function setupVoice(turn) {
  return {
    send: async (call, recorded) => {
      const form = new FormData();
      form.append("audio", recorded.blob, "rec." + recorded.ext);
      form.append("expected_version", String(turn.version));
      const res = await fetch("/api/calls/" + call.id + "/setup-voice", { method: "POST", body: form });
      if (!res.ok) throw new Error("setup-voice " + res.status);
      return res.json();
    },
    done: async (call, next, lines, replies) => {
      if (next.ended) {
        lines.textContent = "";
        if (next.heard) lines.append(node("p", "call-card__status", "You said: " + next.heard));
        await finishCall(call, next, lines, replies);
      } else {
        await renderActiveSetup(call, next, next.heard);
      }
    },
  };
}

async function onSetupReply(call, turn, option, card, lines, replies) {
  stopSpeaking(); // a tap while Nadi is talking moves the call on
  setReplyControls(replies, true);
  try {
    const res = await fetch("/api/calls/" + call.id + "/setup-reply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ option_id: option.id, expected_version: turn.version }),
    });
    if (!res.ok) throw new Error("setup-reply " + res.status);
    const next = await res.json();
    if (next.ended) {
      lines.textContent = "";
      await finishCall(call, next, lines, replies);
    } else {
      await renderActiveSetup(call, next);
    }
  } catch (err) {
    console.error(err);
    card.append(node("p", "notice", "Could not send that. Showing where the call is."));
    current = null; // let the next sync redraw the call from the server
    syncState();
  }
}

// A dose call (Phase 3): the medicine question, one button per option the server offers (Taken, Not yet), each quoting
// the version it answers, and the same hold-to-talk mic as the setup call: the audio goes to /dose-voice and taps always
// work. A turn that goes on (an unclear reply asked again) is drawn again; `heard` is what the patient said, shown once.
async function renderActiveDose(call, turn, heard = null) {
  current = { id: call.id, state: "active", kind: "dose" };
  showChat(false);
  const card = setCard("call-card");
  card.append(node("h2", "", "In a call with Nadi"));
  const lines = node("div", "");
  card.append(lines);
  if (heard) lines.append(node("p", "call-card__status", "You said: " + heard));
  const replies = node("div", "quick-replies");
  for (const option of turn.options || []) {
    replies.append(button(option.label, "btn--primary", () => onDoseReply(call, turn, option, card, lines, replies)));
  }
  let mic = null;
  if (canRecord()) {
    mic = node("button", "mic-btn", "Hold to talk");
    mic.type = "button";
    mic.disabled = true; // half-duplex: no recording while Nadi is speaking
    const countdown = node("span", "countdown", "");
    countdown.setAttribute("aria-live", "off");
    replies.append(mic, countdown);
    wireMic(call, mic, countdown, card, lines, replies, doseVoice(turn));
  } else {
    card.append(node("p", "hint", VOICE_HINT));
  }
  card.append(replies);
  const stillCurrent = () => current && current.id === call.id && current.state === "active" && current.turn === turn;
  current.turn = turn;
  await showAndSpeak(lines, turn.say, stillCurrent);
  if (mic && stillCurrent()) mic.disabled = false;
}

// What wireMic sends and does with the answer on a dose call: the recording goes to /dose-voice with the version this
// turn is answering; the next turn (or the closing line) follows, with what was heard shown once.
function doseVoice(turn) {
  return {
    send: async (call, recorded) => {
      const form = new FormData();
      form.append("audio", recorded.blob, "rec." + recorded.ext);
      form.append("expected_version", String(turn.version));
      const res = await fetch("/api/calls/" + call.id + "/dose-voice", { method: "POST", body: form });
      if (!res.ok) throw new Error("dose-voice " + res.status);
      return res.json();
    },
    done: async (call, next, lines, replies) => {
      if (next.ended) {
        lines.textContent = "";
        if (next.heard) lines.append(node("p", "call-card__status", "You said: " + next.heard));
        await finishCall(call, next, lines, replies);
      } else {
        await renderActiveDose(call, next, next.heard);
      }
    },
  };
}

async function onDoseReply(call, turn, option, card, lines, replies) {
  stopSpeaking(); // a tap while Nadi is talking moves the call on
  setReplyControls(replies, true);
  try {
    const res = await fetch("/api/calls/" + call.id + "/dose-reply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ option_id: option.id, expected_version: turn.version }),
    });
    if (!res.ok) throw new Error("dose-reply " + res.status);
    const next = await res.json();
    if (next.ended) {
      lines.textContent = "";
      await finishCall(call, next, lines, replies);
    } else {
      await renderActiveDose(call, next);
    }
  } catch (err) {
    console.error(err);
    card.append(node("p", "notice", "Could not send that. Showing where the call is."));
    current = null; // let the next sync redraw the call from the server
    syncState();
  }
}

async function renderActive(call, turn) {
  if (call.kind === "setup") return renderActiveSetup(call, turn);
  if (call.kind === "dose") return renderActiveDose(call, turn);
  current = { id: call.id, state: "active" };
  showChat(false);
  const card = setCard("call-card");
  card.append(node("h2", "", "In a call with Nadi"));
  const lines = node("div", "");
  card.append(lines);
  const replies = node("div", "quick-replies");
  for (const label of turn.quick_replies) {
    replies.append(button(label, "btn--primary", () => onReply(call, label, card, lines, replies)));
  }
  let mic = null;
  if (canRecord()) {
    mic = node("button", "mic-btn", "Hold to talk");
    mic.type = "button";
    mic.disabled = true; // half-duplex: no recording while Nadi is speaking
    const countdown = node("span", "countdown", "");
    countdown.setAttribute("aria-live", "off");
    replies.append(mic, countdown);
    wireMic(call, mic, countdown, card, lines, replies);
  } else {
    card.append(node("p", "hint", VOICE_HINT));
  }
  card.append(replies);
  await showAndSpeak(lines, turn.say);
  // The call may have ended or moved on while Nadi was speaking.
  if (mic && current && current.id === call.id && current.state === "active") mic.disabled = false;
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

// Shows what was received and plays Nadi's closing line, then returns to idle.
async function finishCall(call, turn, lines, replies) {
  current = { id: call.id, state: "ended" };
  replies.remove();
  const rec = turn.received;
  let note = "Reply received";
  if (rec) {
    note = rec.kind === "voice" && rec.text ? "You said: " + rec.text : rec.note + (rec.text ? ": " + rec.text : "");
  }
  if (call.kind === "test") lines.append(node("p", "call-card__status", note));
  await showAndSpeak(lines, turn.say);
  idleLater();
}

function setReplyControls(replies, disabled) {
  for (const b of replies.querySelectorAll("button")) b.disabled = disabled;
}

async function onReply(call, value, card, lines, replies) {
  setReplyControls(replies, true);
  try {
    const res = await fetch("/api/calls/" + call.id + "/reply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ type: "choice", value }),
    });
    if (!res.ok) throw new Error("reply " + res.status);
    await finishCall(call, await res.json(), lines, replies);
  } catch (err) {
    console.error(err);
    setReplyControls(replies, false);
    card.append(node("p", "notice", "Could not send the reply. Try again."));
  }
}

async function sendVoice(call, recorded) {
  const form = new FormData();
  form.append("audio", recorded.blob, "rec." + recorded.ext);
  form.append("duration_ms", String(recorded.durationMs));
  const res = await fetch("/api/calls/" + call.id + "/reply-voice", { method: "POST", body: form });
  if (!res.ok) throw new Error("reply-voice " + res.status);
  return res.json();
}

// What the plain test call does with a recording: upload it to /reply-voice and finish the call.
const TEST_CALL_VOICE = { send: sendVoice, done: finishCall };

// Hold to talk. `pressed` guards against releasing before the microphone has opened.
function wireMic(call, mic, countdown, card, lines, replies, voice = TEST_CALL_VOICE) {
  let pressed = false;
  let recording = null;
  let starting = false; // true while startRecording is awaiting the microphone permission
  let sending = false; // true while a finished recording is being uploaded

  async function begin() {
    if (mic.disabled || recording || sending) return;
    if (starting) {
      // A start is already pending: let it serve this press instead of opening a second recorder.
      pressed = true;
      return;
    }
    pressed = true;
    starting = true;
    try {
      const controller = await startRecording({
        maxMs: MAX_RECORD_MS,
        onTick: (remaining) => {
          countdown.textContent = Math.ceil(remaining / 1000) + " s left";
          if (remaining <= 0) end(); // the 15 s cap: send what was recorded
        },
      });
      if (!pressed) {
        // Released while the permission prompt was open: nothing to send.
        controller.cancel();
        countdown.textContent = "";
        return;
      }
      recording = controller;
      mic.classList.add("mic-btn--recording");
      mic.textContent = "Recording... release to send";
    } catch (err) {
      pressed = false;
      console.error(err);
      card.append(
        node(
          "p",
          "notice",
          err && err.name === "NotAllowedError"
            ? "Microphone permission was denied. Tap a reply instead."
            : "Could not start recording. Tap a reply instead.",
        ),
      );
    } finally {
      starting = false;
    }
  }

  async function end() {
    pressed = false;
    if (!recording) return;
    const controller = recording;
    recording = null;
    mic.classList.remove("mic-btn--recording");
    mic.textContent = "Hold to talk";
    countdown.textContent = "";
    setReplyControls(replies, true);
    sending = true;
    try {
      const turn = await voice.send(call, await controller.stop());
      await voice.done(call, turn, lines, replies);
    } catch (err) {
      console.error(err);
      setReplyControls(replies, false);
      card.append(node("p", "notice", "Could not send the voice reply. Try again or tap a reply."));
    } finally {
      sending = false;
    }
  }

  mic.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    begin();
  });
  for (const name of ["pointerup", "pointerleave", "pointercancel"]) {
    mic.addEventListener(name, end);
  }
  mic.addEventListener("keydown", (event) => {
    if ((event.key === " " || event.key === "Enter") && !event.repeat) {
      event.preventDefault();
      begin();
    }
  });
  mic.addEventListener("keyup", (event) => {
    if (event.key === " " || event.key === "Enter") end();
  });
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
  // A setup call's own reply already showed how it ended on this screen.
  if (current.state === "active" && ["agreed", "refused", "not_now", "setup_failed"].includes(data.outcome)) return;
  // A dose call's own tap already showed how it ended (the SSE call.ended can arrive before the reply is drawn).
  if (current.state === "active" && ["taken", "not_yet", "not_eaten", "warning", "stopped"].includes(data.outcome)) return;
  renderEnded(data.outcome === "no_answer" ? "Missed call" : "Call ended");
}

export function mountPhone(el, { fullScreen = false } = {}) {
  el.textContent = "";
  root = node("div", "");
  chatSlot = node("div", "");
  el.append(root, chatSlot);
  chat = mountChat(chatSlot);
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
    renderRinging({ id: data.call_id, kind: data.kind, language: data.language, slot_label: data.slot_label });
  });
  onEvent("call.ended", onCallEnded);
  onEvent("calls.reset", renderIdle);
  onReconnect(syncState);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") syncState();
  });
}
