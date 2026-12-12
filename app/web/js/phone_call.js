// The in-call screen of the simulated phone: timer, live captions (Nadi's lines and what the patient said), a passive
// status area (Nadi is speaking / Listening / Thinking / Microphone muted), Mute, Speaker, a keypad that does nothing,
// and End call. It is a voice call: there are no reply buttons and no hold-to-talk mic on the phone.
//
// The hands-free loop: Nadi speaks (voice_io.speak) -> when the audio has ended the microphone opens by itself ->
// the patient talks -> the end of speech is detected in the browser (recorder.js, AnalyserNode level) -> the audio is
// posted to the call's voice route -> Nadi's reply plays -> the microphone opens again, until the call ends.
// The microphone is never open while Nadi speaks or a request is running. The audio stays in memory only.
// Routes: dose-reply/dose-voice, setup-reply/setup-voice, reply/reply-voice, hangup (existing, unchanged).
// Exception: the welcome call has one OK, call me consent button (consent is only ever recorded by an explicit tap,
// never by voice). After that tap the consent card is removed for the rest of the call and the welcome call is a voice
// call like any other: it listens after every Nadi line. With no live speech-to-text, or no microphone, the replies
// are offered only in the Demo controls beside the phone (hooks.demo), never on the phone.
// DOM is built with el()/textContent only. Every string from the server is untrusted.
import { el } from "./cg_common.js";
import { canRecord, startRecording } from "./recorder.js";
import { setPlayback, speak, stopSpeaking } from "./voice_io.js";
import { dtmf } from "./phone_audio.js";
import { t } from "./phone_text.js";

// Voice activity detection. The level watcher itself is in recorder.js (speech = level above max(0.015, 3 x noise floor)
// for 150 ms in total; level read every 50 ms from an AnalyserNode, no dependency).
const SILENCE_MS = 1200; // quiet after speech that ends the utterance
const NO_SPEECH_FIRST_MS = 12000; // the first silence: wait this long before the silence reply
const NO_SPEECH_NEXT_MS = 8000; // later silences
const MAX_RECORD_MS = 15000; // the speech-to-text limit
const LISTEN_DELAY_MS = 300; // after Nadi's audio ends, so its tail is not heard as speech
const SILENCE_OPTION = "no_speech"; // dose.NO_SPEECH, accepted at every question of a dose or setup call
const KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#"];

// What each kind of call is answered on. `versioned` calls quote the turn they answer.
const ROUTES = {
  dose: { reply: (id) => "/api/calls/" + id + "/dose-reply", voice: (id) => "/api/calls/" + id + "/dose-voice", versioned: true },
  setup: { reply: (id) => "/api/calls/" + id + "/setup-reply", voice: (id) => "/api/calls/" + id + "/setup-voice", versioned: true },
  test: { reply: (id) => "/api/calls/" + id + "/reply", voice: (id) => "/api/calls/" + id + "/reply-voice", versioned: false },
  emergency: { reply: (id) => "/api/calls/" + id + "/reply", voice: (id) => "/api/calls/" + id + "/reply-voice", versioned: false }, // Nadi's check-back call: ends like the test call
  // The patient calls Nadi (simulated): an open conversation. The welcome call becomes the same kind of conversation after its OK.
  inbound: { reply: (id) => "/api/calls/" + id + "/talk", voice: (id) => "/api/calls/" + id + "/talk-voice", versioned: false },
};
const LISTEN_FIRST_MS = 2500; // an inbound call: Nadi stays silent this long with the microphone open before it greets

function options(turn) {
  if (turn.options && turn.options.length) return turn.options;
  return (turn.quick_replies || []).map((label) => ({ id: label, label }));
}

function clock(seconds) {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return String(m).padStart(2, "0") + ":" + String(s).padStart(2, "0");
}

async function sttIsLive() {
  try {
    const res = await fetch("/api/capabilities");
    const body = await res.json();
    return Boolean(body && body.capabilities && body.capabilities.stt && body.capabilities.stt.mode === "live");
  } catch (err) {
    console.error(err);
    return false;
  }
}

export function startCall({ root, call, turn, lang, onEnded, hooks = {} }) {
  const routes = ROUTES[call.kind] || ROUTES.test;
  const welcome = call.kind === "test" && call.slot_label === "welcome";
  const inbound = call.kind === "inbound";
  let consentPending = welcome && (turn.say || []).some((line) => line.phrase_id === "test_call"); // the OK tap comes first
  const talking = () => inbound || (welcome && !consentPending); // an open conversation: the talk routes
  const talkUrl = (suffix) => "/api/calls/" + call.id + "/" + suffix;
  let listenFirst = inbound; // the first listen of an inbound call is the short listen-first window
  let silences = 0; // how many times in a row nobody spoke
  let bargeWaiting = false; // the microphone is open while Nadi speaks, waiting for the patient to talk over it
  const startedAt = Date.now();
  let current = turn;
  let over = false;
  let busy = false;
  let muted = false;
  let loud = false;
  let timer = null;
  let speaking = false;
  let recorder = null; // the open microphone recording, while the patient's turn is on
  let listenGen = 0; // a newer listen or a cancel retires the older one
  let listenTimer = null;
  let sttLive = false;
  let sttKnown = false;
  let micState = canRecord() ? "ask" : "none"; // ask | ok | denied | none
  setPlayback({ mute: false, speaker: false });

  // ---- layout ----
  const timerText = el("span", "ph-call-time", "00:00");
  const head = el("div", "ph-call-head");
  head.append(el("h2", "ph-call-name", "Nadi"), el("p", "ph-call-sub"));
  head.lastChild.append(timerText, document.createTextNode(" - " + t(lang, "simulatedCall")));
  const log = el("div", "ph-log", null, { role: "log", "aria-live": "polite", "aria-label": "Captions" });
  const notice = el("p", "ph-notice");
  notice.hidden = true;

  // The passive status area: what the call is doing right now, and a live level while it listens.
  const statusText = el("p", "ph-status-text", "", { role: "status" });
  const level = el("div", "ph-level", null, { "aria-hidden": "true" });
  const levelFill = el("span");
  level.append(levelFill);
  const status = el("div", "ph-status");
  status.append(el("span", "ph-status-dot", null, { "aria-hidden": "true" }), statusText, level);
  const micFix = el("div", "ph-fix");
  micFix.hidden = true;
  const micRetry = el("button", "ph-retry", t(lang, "micRetry"), { type: "button" });
  micFix.append(micRetry);

  // Welcome call only: one full-width consent button, a permission-sheet style card, separate from the voice loop.
  const consent = el("div", "ph-consent", null, { role: "group", "aria-label": t(lang, "consentOk") });
  consent.hidden = true;
  const consentBtn = el("button", "ph-consent-btn", t(lang, "consentOk"), { type: "button" });
  consent.append(el("p", "ph-consent-note", t(lang, "consentNote")), consentBtn);

  // Inbound call: the escalation question's taps (doctor / hospital / no). The same choices can be spoken.
  const choices = el("div", "ph-options", null, { role: "group" });
  choices.hidden = true;

  const tool = (key, name) => {
    const b = el("button", "ph-tool", null, { type: "button", "aria-pressed": "false", "aria-label": t(lang, key) });
    b.append(el("span", "ph-tool-ico", name), el("span", "ph-tool-word", t(lang, key)));
    return b;
  };
  const muteBtn = tool("mute", "M");
  const speakerBtn = tool("speaker", "S");
  const keypadBtn = tool("keypad", "#");
  const tools = el("div", "ph-tools");
  tools.append(muteBtn, speakerBtn, keypadBtn);

  const endBtn = el("button", "ph-end", t(lang, "endCall"), { type: "button" });
  const endWrap = el("div", "ph-endwrap");
  endWrap.append(endBtn);

  const pad = el("div", "ph-keypad", null, { role: "dialog", "aria-label": t(lang, "keypad") });
  pad.hidden = true;
  const readout = el("output", "ph-readout", "", { "aria-live": "off" });
  const grid = el("div", "ph-keys");
  for (const key of KEYS) {
    const b = el("button", "ph-key", key, { type: "button" });
    b.addEventListener("click", () => {
      readout.textContent = (readout.textContent + key).slice(-18);
      dtmf(key);
    });
    grid.append(b);
  }
  const padClose = el("button", "ph-padclose", t(lang, "hideKeypad"), { type: "button" });
  pad.append(readout, grid, el("p", "ph-hint", t(lang, "keypadNote")), padClose);

  root.replaceChildren(head, log, notice, status, micFix, consent, choices, tools, endWrap, pad);

  // ---- helpers ----
  const say = (text) => {
    notice.textContent = text;
    notice.hidden = !text;
  };
  const bubble = (who, text) => {
    const b = el("div", "ph-bubble ph-bubble--" + who);
    if (text !== null) b.append(el("p", "caption", text));
    log.append(b);
    log.scrollTop = log.scrollHeight;
    return b;
  };
  const listening = () => Boolean(recorder);
  const listenEnabled = () => !consentPending && sttKnown && sttLive && (micState === "ok" || micState === "ask");

  function setStatus(key, mode) {
    statusText.textContent = key ? t(lang, key) : "";
    status.dataset.mode = mode || "idle";
    if (mode !== "listening") levelFill.style.setProperty("transform", "scaleX(0)");
  }

  // Tells the Demo controls (outside the phone) what a tap reply would be right now, and whether to offer it.
  function publish() {
    if (!hooks.demo) return;
    const turnOptions = current && !current.ended && !consentPending ? options(current) : [];
    const show = !over && !consentPending && (!sttKnown ? false : !sttLive || micState === "denied" || micState === "none");
    hooks.demo({ show, options: turnOptions, busy, send: onTap, type: talking() ? onType : null });
  }

  function paintIdleStatus() {
    if (over) return;
    if (consentPending) return setStatus("", "idle");
    if (!sttKnown) return setStatus("", "idle");
    if (!sttLive) return setStatus("noStt", "idle");
    if (micState === "none") return setStatus("noMic", "idle");
    if (micState === "denied") return setStatus("micAllow", "idle");
    if (speaking) return setStatus("speaking", "speaking");
    if (busy) return setStatus("thinking", "thinking");
    if (muted) return setStatus("muted", "muted");
    if (listening()) return setStatus("listening", "listening");
    return setStatus("", "idle");
  }

  // No microphone, permission denied or no live speech-to-text: the answers are offered as buttons on the phone itself
  // (silently: Nadi does not talk over the screen).
  const tapMode = () => !consentPending && !over && (micState === "denied" || micState === "none" || (sttKnown && !sttLive));

  function refresh() {
    if (current) paintChoices(current);
    micFix.hidden = !(micState === "denied" && sttLive && !consentPending);
    paintIdleStatus();
    publish();
  }

  timer = setInterval(() => {
    timerText.textContent = clock(Math.floor((Date.now() - startedAt) / 1000));
  }, 1000);

  function stopListening() {
    listenGen += 1;
    if (listenTimer) clearTimeout(listenTimer);
    listenTimer = null;
    if (recorder) {
      const r = recorder;
      recorder = null;
      r.cancel();
    }
  }

  async function conclude(forcedOutcome) {
    if (over) return;
    over = true;
    clearInterval(timer);
    stopListening();
    stopSpeaking();
    hooks.demo?.(null);
    let outcome = forcedOutcome || null;
    if (!outcome) {
      try {
        const res = await fetch("/api/phone/call-info/" + call.id);
        if (res.ok) outcome = (await res.json()).outcome;
      } catch (err) {
        console.error(err);
      }
    }
    onEnded(outcome, Math.floor((Date.now() - startedAt) / 1000));
  }

  // Opens the microphone for the patient's turn. Never while Nadi speaks, a request runs, or the microphone is muted.
  async function listen(duringSpeech = false) {
    if (over || busy || (speaking && !duringSpeech) || muted || recorder || !listenEnabled() || current.ended) return;
    const mine = ++listenGen;
    let controller = null;
    let finished = false;
    const finish = async (silent) => {
      if (finished || mine !== listenGen || controller !== recorder) return;
      finished = true;
      recorder = null;
      busy = true;
      refresh();
      listenFirst = false;
      if (silent) {
        controller.cancel();
        await sendSilence();
        return;
      }
      try {
        await onAudio(await controller.stop());
      } catch (err) {
        busy = false;
        if (err && err.message === "too_short") {
          refresh();
          listen(); // a click or a cough: just listen again
          return;
        }
        console.error(err);
        await recover();
      }
    };
    try {
      controller = await startRecording({
        maxMs: MAX_RECORD_MS,
        onTick: (remaining) => {
          if (remaining > 0) return;
          if (bargeWaiting) {
            // nobody talked over Nadi: drop this recording, the normal listen opens when Nadi has finished
            if (controller === recorder) recorder = null;
            controller.cancel();
            return;
          }
          finish(false); // the hard stop: send what was said
        },
        endpoint: {
          silenceMs: SILENCE_MS,
          noSpeechMs: duringSpeech ? MAX_RECORD_MS * 2 : listenFirst ? LISTEN_FIRST_MS : silences === 0 ? NO_SPEECH_FIRST_MS : NO_SPEECH_NEXT_MS,
          onSpeechStart: () => {
            if (mine !== listenGen || !bargeWaiting) return;
            bargeWaiting = false; // barge-in: the patient started talking over Nadi, so Nadi stops and listens
            stopSpeaking();
          },
          onSpeechEnd: () => finish(false),
          onNoSpeech: () => finish(true),
          onLevel: (rms) => {
            if (mine === listenGen) levelFill.style.setProperty("transform", "scaleX(" + Math.min(1, rms * 8).toFixed(2) + ")");
          },
        },
      });
    } catch (err) {
      console.error(err);
      if (mine !== listenGen) return;
      micState = String(err).startsWith("NotAllowedError") || String(err).startsWith("SecurityError") ? "denied" : "none";
      refresh();
      return;
    }
    if (mine !== listenGen || over || busy || (speaking && !duringSpeech) || muted) {
      controller.cancel(); // something else took the turn while the permission prompt was open
      return;
    }
    recorder = controller;
    micState = "ok";
    refresh();
  }

  function listenSoon() {
    if (listenTimer) clearTimeout(listenTimer);
    listenTimer = setTimeout(listen, LISTEN_DELAY_MS);
  }

  async function showTurn(next, heard) {
    current = next;
    if (heard) bubble("you", t(lang, "youSaid") + heard);
    const lines = next.say || [];
    const words = lines.length ? bubble("nadi", null) : null;
    if (words) words.lang = lang;
    consent.hidden = true;
    paintChoices(next);
    stopListening();
    speaking = lines.length > 0;
    refresh();
    bargeWaiting = false;
    if (speaking && inbound && !next.ended && listenEnabled() && micState === "ok") {
      bargeWaiting = true;
      listen(true); // barge-in: the microphone is open while Nadi speaks
    }
    if (words) await speak(lines, words); // the captions go into the bubble at once; the voice follows
    if (bargeWaiting) {
      bargeWaiting = false; // nobody talked over it: the normal listen below takes over
      stopListening();
    }
    speaking = false;
    log.scrollTop = log.scrollHeight;
    if (over) return;
    if (next.ended) return conclude();
    if (consentPending) consent.hidden = false; // after Nadi's opening line
    refresh();
    listenSoon();
  }

  function paintChoices(next) {
    choices.replaceChildren();
    const list = next.ended ? [] : inbound ? next.options || [] : tapMode() ? options(next) : [];
    choices.hidden = list.length === 0;
    for (const option of list) {
      const b = el("button", "ph-option", option.label, { type: "button" });
      b.addEventListener("click", () => onTap(option));
      choices.append(b);
    }
  }

  async function advance(res) {
    if (!res.ok) throw new Error("reply " + res.status);
    const next = await res.json();
    busy = false;
    if (consentPending) {
      consentPending = false; // her OK is recorded: from here the welcome call is a spoken conversation
      consent.remove(); // the consent card is gone for the rest of the call; no later turn can show it again
      if (welcome) await askMicrophone();
    }
    await showTurn(next, next.heard || (next.received && next.received.kind === "voice" ? next.received.text : null));
  }

  async function recover() {
    busy = false;
    if (over) return; // the call was ended on this phone: a late reply is simply dropped
    try {
      const res = await fetch("/api/phone/state");
      const data = await res.json();
      if (data.call && data.call.turn && data.call.id === call.id) {
        say(t(lang, "couldNot"));
        await showTurn(data.call.turn, null);
      } else {
        // the call has already ended (hang-up, timeout): back to the home screen, quietly
        over = true;
        clearInterval(timer);
        stopListening();
        stopSpeaking();
        hooks.demo?.(null);
        if (hooks.home) hooks.home();
        else onEnded(null, Math.floor((Date.now() - startedAt) / 1000));
      }
    } catch (err) {
      console.error(err);
      say(t(lang, "couldNot"));
    }
  }

  // A tap reply: only the welcome call's consent button and the Demo controls' "Demo replies" send this.
  async function onTap(option) {
    if (busy || over) return;
    busy = true;
    stopListening();
    stopSpeaking(); // a tap while Nadi is talking moves the call on
    speaking = false;
    say("");
    consent.hidden = true;
    choices.hidden = true;
    listenFirst = false;
    bubble("you", option.label);
    refresh();
    try {
      const talkTap = talking();
      const body = talkTap
        ? { option: option.id }
        : routes.versioned
          ? { option_id: option.id, expected_version: current.version }
          : { type: "choice", value: option.id };
      const url = talkTap ? talkUrl("talk") : routes.reply(call.id);
      await advance(await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }));
    } catch (err) {
      console.error(err);
      await recover();
    }
  }

  // Demo controls: the patient's words typed (no microphone, or no live speech-to-text).
  async function onType(text) {
    if (busy || over || !text.trim()) return;
    busy = true;
    stopListening();
    stopSpeaking();
    speaking = false;
    listenFirst = false;
    say("");
    choices.hidden = true;
    bubble("you", text);
    refresh();
    try {
      await advance(await fetch(talkUrl("talk"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) }));
    } catch (err) {
      console.error(err);
      await recover();
    }
  }

  async function onAudio(recorded) {
    if (over) return;
    silences = 0;
    busy = true;
    say("");
    refresh();
    try {
      const form = new FormData();
      form.append("audio", recorded.blob, "rec." + recorded.ext);
      if (routes.versioned) form.append("expected_version", String(current.version));
      else form.append("duration_ms", String(recorded.durationMs));
      await advance(await fetch(talking() ? talkUrl("talk-voice") : routes.voice(call.id), { method: "POST", body: form }));
    } catch (err) {
      console.error(err);
      await recover();
    }
  }

  // Nobody spoke for NO_SPEECH_MS. Dose and setup calls take the documented silence reply, so Nadi re-asks or ends by
  // its own rules; a test call has no silence reply, so it simply keeps listening.
  async function sendSilence() {
    silences += 1;
    if (talking()) {
      try {
        await advance(await fetch(talkUrl("talk"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ silence: true }) }));
      } catch (err) {
        console.error(err);
        await recover();
      }
      return;
    }
    if (!routes.versioned) {
      busy = false;
      refresh();
      listenSoon();
      return;
    }
    try {
      await advance(
        await fetch(routes.reply(call.id), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ option_id: SILENCE_OPTION, expected_version: current.version }),
        }),
      );
    } catch (err) {
      console.error(err);
      await recover();
    }
  }

  // ---- microphone permission: asked when the call is accepted ----
  async function askMicrophone() {
    if (!canRecord()) {
      micState = "none";
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      for (const track of stream.getTracks()) track.stop();
      micState = "ok";
    } catch (err) {
      console.error(err);
      micState = String(err).startsWith("NotAllowedError") || String(err).startsWith("SecurityError") ? "denied" : "none";
    }
  }

  micRetry.addEventListener("click", async () => {
    micRetry.disabled = true;
    await askMicrophone();
    micRetry.disabled = false;
    refresh();
    listenSoon();
  });

  consentBtn.addEventListener("click", () => {
    const first = options(current)[0] || { id: "OK", label: "OK" };
    onTap(first);
  });

  muteBtn.addEventListener("click", () => {
    muted = !muted; // a real phone's Mute: the patient's microphone, not Nadi's voice
    muteBtn.setAttribute("aria-pressed", String(muted));
    muteBtn.classList.toggle("ph-tool--on", muted);
    if (muted) stopListening();
    refresh();
    if (!muted) listenSoon();
  });
  speakerBtn.addEventListener("click", () => {
    loud = !loud; // Nadi's volume: loud or the normal call volume
    speakerBtn.setAttribute("aria-pressed", String(loud));
    speakerBtn.classList.toggle("ph-tool--on", loud);
    setPlayback({ mute: false, speaker: loud });
  });
  const togglePad = (open) => {
    pad.hidden = !open;
    keypadBtn.setAttribute("aria-pressed", String(open));
    (open ? padClose : keypadBtn).focus();
  };
  keypadBtn.addEventListener("click", () => togglePad(pad.hidden));
  padClose.addEventListener("click", () => togglePad(false));
  pad.addEventListener("keydown", (event) => {
    if (event.key === "Escape") togglePad(false);
  });
  endBtn.addEventListener("click", async () => {
    if (over) return;
    stopListening();
    stopSpeaking();
    try {
      await fetch("/api/calls/" + call.id + "/hangup", { method: "POST" });
    } catch (err) {
      console.error(err);
    }
    conclude("abandoned");
  });

  // Start: the opening line plays at once; the microphone permission and the speech-to-text mode are settled meanwhile.
  sttIsLive().then((live) => {
    sttLive = live;
    sttKnown = true;
    refresh();
    if (!speaking) listenSoon();
  });
  (consentPending ? Promise.resolve() : askMicrophone()).then(() => {
    refresh();
    if (!speaking) listenSoon();
  });
  showTurn(turn, null);
  if (inbound) {
    // listen first, then greet: with no live microphone the silence reply is sent once the window has passed
    setTimeout(() => {
      if (!over && listenFirst && !busy && !(sttKnown && sttLive && (micState === "ok" || micState === "ask") && recorder)) {
        listenFirst = false;
        stopListening();
        busy = true;
        refresh();
        sendSilence();
      }
    }, LISTEN_FIRST_MS + 1500);
  }
  return {
    // The server ended the call (its own timeout, a reset): show the end screen with that outcome.
    endedByServer: (outcome) => conclude(outcome),
    isOver: () => over,
    callId: call.id,
  };
}
