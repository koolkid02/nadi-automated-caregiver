// The incoming call as a full-screen overlay on the patient's page (Phase 3.1, D-04): a big green Answer and a big
// red Decline, then Nadi's lines as captions that are also spoken, one big button per option and a hold-to-talk mic.
// It reuses the setup-call routes and the phone doorbell unchanged. Every string from the server is untrusted: DOM is
// built with createElement/textContent only.
import { onEvent, onReconnect } from "./sse.js";
import { canRecord } from "./recorder.js";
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
  let current = null; // {id, kind, language, state: "ringing" | "active" | "ended", turn, timer}

  function shell() {
    return document.getElementById("pa-shell");
  }

  function close() {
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
    current = { id: call.id, kind: call.kind, language: lang, state: "ringing", turn: null, timer: null };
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
    const replies = node("div", "pa-call-replies");
    for (const option of turn.options || []) {
      const b = node("button", "pa-call-opt", option.label);
      b.type = "button";
      b.addEventListener("click", () => onOption(call, turn, option, div, showNotice));
      replies.append(b);
    }
    let mic = null;
    if (canRecord()) {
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
      replies.append(mic, countdown);
    } else {
      replies.append(node("p", "hint", VOICE_HINT));
    }
    div.append(replies, notice);
    const stillCurrent = () => current && current.id === call.id && current.state === "active" && current.turn === turn;
    await speak(turn.say, lines); // the words are always shown; a line with no voice just stays silent
    if (mic && stillCurrent()) mic.disabled = false;
  }

  async function advance(call, next) {
    if (!current || current.id !== call.id) return;
    if (next.ended) await finish(call, next);
    else await renderActive(call, next, next.heard || null);
  }

  async function onOption(call, turn, option, div, showNotice) {
    stopSpeaking(); // a tap while Nadi is talking moves the call on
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
      const res = await fetch(CALL_KINDS[current.kind].voice(call.id), { method: "POST", body: form });
      if (!res.ok) throw new Error("voice " + res.status);
      await advance(call, await res.json());
    } catch (err) {
      console.error(err);
      showNotice(NOTICE);
      current.turn = null;
      sync();
    }
  }

  // The closing lines, spoken, then the ended screen; the thread refreshes when the overlay closes.
  async function finish(call, turn) {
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
