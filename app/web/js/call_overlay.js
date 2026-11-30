// The incoming call as a full-screen overlay on the patient's page (Phase 3.1, D-04): a big green Answer and a big
// red Decline, then Nadi's lines as captions that are also spoken, one big button per option and a hold-to-talk mic.
// It reuses the setup-call routes and the phone doorbell unchanged. Every string from the server is untrusted: DOM is
// built with createElement/textContent only.
import { onEvent, onReconnect } from "./sse.js";
import { canRecord, startRecording } from "./recorder.js";
import { unlockAudio, speak, stopSpeaking, holdToTalk } from "./voice_io.js";

// What each kind of call says and which routes it uses. `own` are the outcomes this screen's own reply produces: the
// call.ended doorbell can arrive before the reply's answer is drawn, so while the call is active here those are ignored
// and the reply's answer draws the ending.
const CALL_KINDS = {
  setup: {
    subtitle: {
      en: "Nadi is calling to set up your medicines",
      hi: "Nadi आपकी दवाइयाँ तय करने के लिए फ़ोन कर रही है",
    },
    reply: (id) => "/api/calls/" + id + "/setup-reply",
    voice: (id) => "/api/calls/" + id + "/setup-voice",
    own: ["agreed", "not_now", "setup_failed"],
  },
  dose: {
    subtitle: {
      en: "Nadi is calling about your medicines",
      hi: "Nadi आपकी दवाइयों के बारे में फ़ोन कर रही है",
    },
    reply: (id) => "/api/calls/" + id + "/dose-reply",
    voice: (id) => "/api/calls/" + id + "/dose-voice",
    own: ["taken", "not_yet", "not_eaten", "warning", "stopped"],
  },
};

const LABELS = {
  calling: { en: "Nadi is calling", hi: "Nadi फ़ोन कर रही है" },
  answer: { en: "Answer", hi: "उठाएं" },
  decline: { en: "Decline", hi: "काटें" },
  later: { en: "Later", hi: "बाद में" },
  ended: { en: "Call ended", hi: "कॉल पूरी हुई" },
  missed: { en: "Missed call", hi: "छूटी हुई कॉल" },
  other: { en: "Answered on another screen", hi: "दूसरी स्क्रीन पर उठा ली गई" },
};

const VOICE_HINT = "Voice needs localhost or HTTPS — tap a reply instead";
const NOTICE = "Could not send that. Showing where the call is.";
const MAX_RECORD_MS = 15000;
const SILENCE_MS = 700; // voice-first: this long a quiet after speech ends the answer
const NO_SPEECH_MS = 7000; // voice-first: no speech this long sends the no_speech reply
const QUIET_LIMIT = 2; // two quiet or failed turns in a row pause listening
const NO_SPEECH_OPTION = "no_speech";
const LISTENING = "Listening…";
const TAP_TO_TALK = "Tap the mic to talk";
const ENDED_MS = 2500;
const DECLINED_MS = 1200;

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}

const SVG_NS = "http://www.w3.org/2000/svg";

// The two round call buttons carry a drawn icon (Call.dc.html): built with createElementNS, never from a string.
function icon(paths, strokeWidth) {
  const svg = document.createElementNS(SVG_NS, "svg");
  for (const [name, value] of Object.entries({
    "aria-hidden": "true",
    width: "36",
    height: "36",
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": strokeWidth,
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
  })) {
    svg.setAttribute(name, value);
  }
  for (const d of paths) {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

const ICON_DECLINE = ["M6 6l12 12M18 6L6 18"];
const ICON_ANSWER = ["M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"];

// One round button with its word underneath (Later, Answer).
function callAction(kind, name, word, paths, strokeWidth) {
  const wrap = node("div", "pa-call-action");
  const button = node("button", "pa-call-btn pa-call-btn--" + kind);
  button.type = "button";
  button.setAttribute("aria-label", name);
  button.append(icon(paths, strokeWidth));
  wrap.append(button, node("div", "", word));
  return { wrap, button };
}

function label(key, lang) {
  return LABELS[key][lang] || LABELS[key].en;
}

export function mountCallOverlay(slot, { onRing, onCallEnded } = {}) {
  let current = null; // {id, kind, language, state: "ringing" | "active" | "ended", turn, timer, quiet, listening}
  let sttLive = false; // voice-first only when speech-to-text is live (a key exists); demo mode keeps the taps

  async function loadSttMode() {
    try {
      const res = await fetch("/api/capabilities");
      if (!res.ok) return;
      const body = await res.json();
      sttLive = Boolean(body && body.capabilities && body.capabilities.stt && body.capabilities.stt.mode === "live");
    } catch (err) {
      console.error(err);
    }
  }
  loadSttMode();

  // An open voice-first recording is discarded before anything else moves the call on (a tap, a new screen, the end).
  function cancelListening() {
    if (current && current.listening) {
      const open = current.listening;
      current.listening = null;
      open.cancelled = true;
      if (open.controller) open.controller.cancel();
    }
  }

  const voiceFirst = () => sttLive && canRecord();

  function shell() {
    return document.getElementById("pa-shell");
  }

  function close() {
    cancelListening();
    if (current && current.timer) clearTimeout(current.timer);
    stopSpeaking();
    slot.textContent = "";
    const main = shell();
    if (main) main.inert = false;
    current = null;
  }

  function screen(modifier, name) {
    slot.textContent = "";
    const div = node("div", "pa-call " + modifier);
    div.setAttribute("role", "dialog");
    div.setAttribute("aria-modal", "true");
    div.setAttribute("aria-label", name);
    slot.append(div);
    const main = shell();
    if (main) main.inert = true;
    return div;
  }

  // The ended screen: shown for a moment, then the overlay closes and the thread refreshes.
  function endScreen(text, delay) {
    if (!current || current.timer) return;
    const call = current;
    cancelListening();
    call.state = "ended";
    stopSpeaking();
    const div = screen("pa-call--active", "Call ended");
    div.append(node("p", "pa-call-ended", text));
    call.timer = setTimeout(() => {
      const id = call.id;
      close();
      if (onCallEnded) onCallEnded(id);
    }, delay);
  }

  function setControls(div, disabled) {
    for (const b of div.querySelectorAll("button")) b.disabled = disabled;
  }

  // ---- ringing ------------------------------------------------------------

  function ring(call) {
    if (!CALL_KINDS[call.kind]) return; // a kind this screen does not carry is ignored
    if (current && current.id === call.id) return;
    if (current && current.state === "active") return;
    close();
    const lang = call.language || "en";
    current = { id: call.id, kind: call.kind, language: lang, state: "ringing", turn: null, timer: null, quiet: 0, listening: null };
    const div = screen("pa-call--ring", "Incoming call from Nadi");
    const top = node("div", "pa-call-top");
    top.append(node("p", "pa-call-kicker", label("calling", lang)));
    top.append(node("div", "pa-call-avatar", "N"));
    top.append(node("p", "pa-call-name", "Nadi"));
    const subtitle = node("p", "pa-call-sub", CALL_KINDS[call.kind].subtitle[lang] || CALL_KINDS[call.kind].subtitle.en);
    subtitle.lang = lang;
    top.append(subtitle);
    const later = callAction("decline", label("decline", lang), label("later", lang), ICON_DECLINE, "2.2");
    later.button.addEventListener("click", () => onDecline(call));
    const answer = callAction("answer", label("answer", lang), label("answer", lang), ICON_ANSWER, "2");
    answer.button.addEventListener("click", () => onAnswer(call, answer.button));
    const actions = node("div", "pa-call-actions");
    actions.append(later.wrap, answer.wrap);
    div.append(top, actions);
    answer.button.focus();
    stopSpeaking();
    if (onRing) onRing();
  }

  async function onAnswer(call, answerButton) {
    unlockAudio(); // synchronously, before any await: this tap is the user gesture browsers require
    answerButton.disabled = true;
    try {
      const res = await fetch("/api/calls/" + call.id + "/answer", { method: "POST" });
      if (res.status === 409) {
        endScreen(label("other", current ? current.language : "en"), DECLINED_MS);
        return;
      }
      if (!res.ok) throw new Error("answer " + res.status);
      await renderActive(call, await res.json());
    } catch (err) {
      console.error(err);
      answerButton.disabled = false;
    }
  }

  async function onDecline(call) {
    try {
      await fetch("/api/calls/" + call.id + "/decline", { method: "POST" });
    } catch (err) {
      console.error(err);
    }
    endScreen(label("ended", current ? current.language : "en"), DECLINED_MS);
  }

  // ---- the call -----------------------------------------------------------

  async function renderActive(call, turn, heard = null) {
    if (!current || current.id !== call.id) return;
    cancelListening();
    const lang = current.language;
    current.state = "active";
    current.turn = turn;
    const div = screen("pa-call--active", "Call with Nadi");
    if (heard) div.append(node("p", "pa-call-heard", "You said: " + heard));
    const lines = node("div", "pa-call-lines");
    lines.lang = lang;
    div.append(lines);
    const notice = node("p", "pa-call-notice", "");
    notice.hidden = true;
    const showNotice = (text) => {
      notice.textContent = text;
      notice.hidden = false;
    };
    const paused = () => current.quiet >= QUIET_LIMIT;
    const voiceMode = voiceFirst();
    const replies = node("div", "pa-call-replies");
    // While speech-to-text is live the taps stay hidden: the patient just speaks. They come back after two quiet or
    // failed turns, and are the only way in when speech-to-text is not live (demo mode).
    const chips = node("div", "pa-call-chips");
    for (const option of turn.options || []) {
      const b = node("button", "pa-call-opt pa-call-opt--small", option.label);
      b.type = "button";
      b.addEventListener("click", () => onOption(call, turn, option, div, showNotice));
      chips.append(b);
    }
    chips.hidden = voiceMode && !paused();
    let mic = null;
    let status = null;
    if (canRecord() && voiceMode) {
      status = node("p", "pa-call-listening", "");
      status.setAttribute("aria-live", "polite");
      mic = node("button", "pa-mic", TAP_TO_TALK);
      mic.type = "button";
      mic.disabled = true; // half-duplex: no recording while Nadi is speaking
      mic.addEventListener("click", () => {
        if (current && current.listening && current.listening.controller) {
          sendNow(call, turn, div, showNotice, mic, status); // a tap while listening sends what was said so far
        } else if (!current.listening) {
          current.quiet = 0;
          listen(call, turn, div, showNotice, mic, status, chips);
        }
      });
      replies.append(status, mic, chips);
    } else if (canRecord()) {
      mic = node("button", "pa-mic", "Hold to talk");
      mic.type = "button";
      mic.disabled = true; // half-duplex: no recording while Nadi is speaking
      const countdown = node("span", "pa-call-count", "");
      countdown.setAttribute("aria-live", "off");
      holdToTalk(mic, {
        maxMs: MAX_RECORD_MS,
        onTick: (remaining) => {
          countdown.textContent = remaining ? Math.ceil(remaining / 1000) + " s left" : "";
        },
        onAudio: (recorded) => onVoice(call, turn, recorded, div, showNotice),
        onError: showNotice,
      });
      replies.append(chips, mic, countdown);
    } else {
      replies.append(chips, node("p", "hint", VOICE_HINT));
    }
    div.append(replies, notice);
    const stillCurrent = () => current && current.id === call.id && current.state === "active" && current.turn === turn;
    await speak(turn.say, lines); // the words are always shown; a line with no voice just stays silent
    if (mic && stillCurrent()) {
      mic.disabled = false;
      if (voiceMode && !paused()) listen(call, turn, div, showNotice, mic, status, chips);
      else if (status) status.textContent = TAP_TO_TALK;
    }
  }

  // Voice-first: start listening by itself once Nadi's line has finished. The recording ends by itself after about
  // 0.7 s of silence (15 s at most); 7 s with no speech sends the no_speech reply, which is never Taken or a yes.
  async function listen(call, turn, div, showNotice, mic, status, chips) {
    if (!current || current.id !== call.id || current.listening || current.turn !== turn) return;
    const open = { controller: null, cancelled: false, sent: false };
    current.listening = open;
    mic.textContent = LISTENING;
    mic.classList.add("pa-mic--listening");
    status.textContent = LISTENING;
    const reset = () => {
      mic.classList.remove("pa-mic--listening");
      mic.textContent = TAP_TO_TALK;
      status.textContent = "";
    };
    try {
      open.controller = await startRecording({
        maxMs: MAX_RECORD_MS,
        endpoint: {
          silenceMs: SILENCE_MS,
          noSpeechMs: NO_SPEECH_MS,
          onSpeechEnd: () => sendNow(call, turn, div, showNotice, mic, status),
          onNoSpeech: () => silence(call, turn, div, showNotice, open, reset),
        },
      });
    } catch (err) {
      console.error(err);
      if (current && current.listening === open) current.listening = null;
      current.quiet = QUIET_LIMIT; // no microphone: the taps and the mic button stay
      chips.hidden = false;
      reset();
      showNotice(
        String(err).startsWith("NotAllowedError")
          ? "Microphone permission was denied. Tap a reply instead."
          : "Could not start recording. Tap a reply instead.",
      );
      return;
    }
    if (open.cancelled || !current || current.listening !== open) open.controller.cancel();
  }

  async function sendNow(call, turn, div, showNotice, mic, status) {
    const open = current && current.listening;
    if (!open || open.sent || !open.controller) return;
    open.sent = true;
    current.listening = null;
    mic.classList.remove("pa-mic--listening");
    mic.textContent = TAP_TO_TALK;
    status.textContent = "";
    let recorded;
    try {
      recorded = await open.controller.stop();
    } catch (err) {
      console.error(err);
      if (current && current.id === call.id && current.turn === turn) {
        await quietTurn(call, turn, div, showNotice); // a clip too short to send is a quiet turn
      }
      return;
    }
    await onVoice(call, turn, recorded, div, showNotice);
  }

  async function silence(call, turn, div, showNotice, open, reset) {
    if (open.sent || open.cancelled || !current || current.listening !== open) return;
    open.sent = true;
    current.listening = null;
    open.controller.cancel(); // nothing is uploaded when no speech was detected
    reset();
    await quietTurn(call, turn, div, showNotice);
  }

  // A quiet turn: tell the server (no_speech, never Taken) and count it; two in a row pause listening.
  async function quietTurn(call, turn, div, showNotice) {
    if (!current || current.id !== call.id) return;
    current.quiet += 1;
    setControls(div, true);
    try {
      const res = await fetch(CALL_KINDS[current.kind].reply(call.id), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ option_id: NO_SPEECH_OPTION, expected_version: turn.version }),
      });
      if (!res.ok) throw new Error("reply " + res.status);
      await advance(call, await res.json());
    } catch (err) {
      console.error(err);
      showNotice(NOTICE);
      current.turn = null;
      sync();
    }
  }

  async function advance(call, next) {
    if (!current || current.id !== call.id) return;
    if (next.ended) await finish(call, next);
    else await renderActive(call, next, next.heard || null);
  }

  async function onOption(call, turn, option, div, showNotice) {
    cancelListening(); // a tap ends an open voice-first recording first
    stopSpeaking(); // a tap while Nadi is talking moves the call on
    current.quiet = 0;
    setControls(div, true);
    try {
      const res = await fetch(CALL_KINDS[current.kind].reply(call.id), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ option_id: option.id, expected_version: turn.version }),
      });
      if (!res.ok) throw new Error("reply " + res.status);
      await advance(call, await res.json());
    } catch (err) {
      console.error(err);
      showNotice(NOTICE);
      current.turn = null;
      sync();
    }
  }

  async function onVoice(call, turn, recorded, div, showNotice) {
    stopSpeaking();
    setControls(div, true);
    try {
      const form = new FormData();
      form.append("audio", recorded.blob, "rec." + recorded.ext);
      form.append("expected_version", String(turn.version));
      // Sizes only, never a word: a few hundred bytes would mean an empty recording (see the server's "stt ..." line).
      console.info("voice upload", recorded.blob.size, "bytes", recorded.mimeType, recorded.durationMs, "ms");
      const res = await fetch(CALL_KINDS[current.kind].voice(call.id), { method: "POST", body: form });
      if (!res.ok) throw new Error("voice " + res.status);
      const next = await res.json();
      // A failed voice reply or an empty transcript is a quiet turn; anything heard resets the count.
      current.quiet = next.voice === "failed" || next.voice === "demo" || !next.heard ? current.quiet + 1 : 0;
      // The server points out the taps after a second unclear answer (the tap-hint line): bring the chips back then too.
      if ((next.say || []).some((s) => s.phrase_id === "setup_tap_doubt_hint")) current.quiet = QUIET_LIMIT;
      await advance(call, next);
    } catch (err) {
      console.error(err);
      showNotice(NOTICE);
      current.turn = null;
      sync();
    }
  }

  // The closing lines, spoken, then the ended screen; the thread refreshes when the overlay closes.
  async function finish(call, turn) {
    cancelListening();
    const lang = current.language;
    current.state = "ended-pending";
    const div = screen("pa-call--active", "Call with Nadi");
    if (turn.heard) div.append(node("p", "pa-call-heard", "You said: " + turn.heard));
    const lines = node("div", "pa-call-lines");
    lines.lang = lang;
    div.append(lines);
    await speak(turn.say, lines);
    if (current && current.id === call.id) endScreen(label("ended", lang), ENDED_MS);
  }

  // ---- server sync --------------------------------------------------------

  async function sync() {
    try {
      const res = await fetch("/api/phone/state");
      if (!res.ok) throw new Error("state " + res.status);
      const { call } = await res.json();
      if (!call) {
        if (current && current.state !== "ended") {
          const id = current.id;
          close();
          if (onCallEnded) onCallEnded(id);
        }
        return;
      }
      if (!CALL_KINDS[call.kind]) return;
      if (current && current.id === call.id && current.turn !== null && current.state === call.state) return;
      if (call.state === "ringing") {
        ring(call);
      } else if (call.turn) {
        if (!current || current.id !== call.id) {
          close();
          current = {
            id: call.id,
            kind: call.kind,
            language: call.language || "en",
            state: "active",
            turn: null,
            timer: null,
            quiet: 0,
            listening: null,
          };
        }
        await renderActive(call, call.turn);
      }
    } catch (err) {
      console.error(err);
    }
  }

  onEvent("call.incoming", (data) => {
    ring({ id: data.call_id, kind: data.kind, language: data.language, slot_label: data.slot_label });
  });
  onEvent("call.ended", (data) => {
    if (!current || current.id !== data.call_id) return;
    if (current.state === "ended" || current.state === "ended-pending") return; // this screen already finished it
    if (current.state === "active" && CALL_KINDS[current.kind].own.includes(data.outcome)) return;
    endScreen(label(data.outcome === "no_answer" ? "missed" : "ended", current.language), ENDED_MS);
  });
  onEvent("calls.reset", () => {
    if (current) close();
  });
  onReconnect(sync);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") sync();
  });
  return { sync };
}
