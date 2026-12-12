// Nadi's voice on the setup screen: committed or cached Bulbul audio when the server has it,
// else a browser voice for the line's language. Captions are always shown, so a screen with no
// voice at all still works. Same patterns as phone.js (which this module never imports or edits).
// DOM is built with createElement/textContent only.
import { startRecording } from "./recorder.js";

const LANGUAGE_NAMES = { en: "English", hi: "Hindi" };
const SPEECH_LANG = { en: "en-IN", hi: "hi-IN" };
const VOICE_WAIT_MS = 1500;
// A safety net so a line that never reports "ended" cannot keep the next one waiting forever.
const MAX_PLAY_MS = 30000;
// A silent 0.1 s WAV. Playing it inside a tap unlocks audio for later playback.
const SILENT_WAV =
  "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=";

let audioEl = null;
let generation = 0; // a newer speak() call cancels the one still running
let abortCurrent = null;
let muted = false; // the simulated phone's Mute: Nadi's voice is silent, the captions still show
let loud = true; // full volume; the simulated phone's Speaker button switches it to the normal call volume
const NORMAL_VOLUME = 0.6;

// Mute and Speaker for the phone page. Applies to the line playing now and to every later one.
export function setPlayback({ mute = muted, speaker = loud } = {}) {
  muted = Boolean(mute);
  loud = Boolean(speaker);
  if (audioEl) {
    audioEl.muted = muted;
    audioEl.volume = loud ? 1 : NORMAL_VOLUME;
  }
}

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}

// Must run synchronously inside a click handler: the tap is the user gesture browsers require
// before they allow any later playback.
export function unlockAudio() {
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
      abortCurrent = null;
      if (err) reject(err);
      else resolve();
    };
    const onEnded = () => done();
    const onError = () => done(new Error("audio error"));
    el.addEventListener("ended", onEnded);
    el.addEventListener("error", onError);
    timer = setTimeout(() => done(), MAX_PLAY_MS);
    abortCurrent = () => {
      el.pause();
      done();
    };
    el.muted = muted;
    el.volume = loud ? 1 : NORMAL_VOLUME;
    el.src = url;
    const p = el.play();
    if (p && p.catch) p.catch((err) => done(err));
  });
}

function speakWithBrowserVoice(say, voice) {
  return new Promise((resolve) => {
    const u = new SpeechSynthesisUtterance(say.text);
    u.voice = voice;
    u.lang = voice.lang || SPEECH_LANG[say.lang] || say.lang;
    u.volume = muted ? 0 : loud ? 1 : NORMAL_VOLUME;
    const timer = setTimeout(resolve, MAX_PLAY_MS);
    const finish = () => {
      clearTimeout(timer);
      abortCurrent = null;
      resolve();
    };
    u.onend = finish;
    u.onerror = finish;
    abortCurrent = () => {
      window.speechSynthesis.cancel();
      finish();
    };
    window.speechSynthesis.speak(u);
  });
}

// Speaks one say item and waits for it to finish. True if it was spoken, false if only the caption shows.
async function speakOne(say) {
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

export function stopSpeaking() {
  generation += 1;
  if (abortCurrent) abortCurrent();
}

// Shows a caption for every line (always) and speaks them in order. A newer call cancels this one.
// Resolves to true when every line was spoken, false when a line had no voice.
export async function speak(says, captionEl) {
  stopSpeaking();
  const mine = generation;
  captionEl.textContent = "";
  for (const say of says) {
    const caption = node("p", "caption", say.text);
    caption.lang = say.lang;
    captionEl.append(caption);
  }
  for (const say of says) {
    if (mine !== generation) return false;
    const spoken = await speakOne(say);
    if (mine !== generation) return false;
    if (!spoken) {
      const name = LANGUAGE_NAMES[say.lang] || say.lang;
      captionEl.append(node("p", "hint", "No " + name + " voice on this device — showing the words instead"));
      return false;
    }
  }
  return true;
}

// Hold to talk (VOICE-02): the caregiver presses and holds the button, speaks, and releases to send. Built like
// phone.js's mic (the single-recorder guards are the ones tests/test_pages.py pins) and reuses recorder.js, which
// releases the microphone on every failure path. The button's own `disabled` is the half-duplex switch: the caller
// disables it while Nadi is speaking or a request is running. The recording is capped at maxMs.
//   onTick(remainingMs)   called while recording; "" is shown when it ends
//   onAudio(recorded)     async; receives {blob, mimeType, ext, durationMs}; the upload happens here
//   onError(message)      the microphone could not be used, or onAudio failed
//   onLabel(text)         optional: told "Recording... release to send" and "Hold to talk" instead of the button's
//                         text being replaced (an icon-only mic keeps its picture and sets its aria-label)
export function holdToTalk(button, { maxMs = 15000, onTick, onAudio, onError, onLabel } = {}) {
  const IDLE_LABEL = "Hold to talk";
  let pressed = false;
  let recording = null;
  let starting = false; // true while startRecording is awaiting the microphone permission
  let sending = false; // true while a finished recording is being uploaded

  const tick = (remaining) => {
    if (onTick) onTick(remaining);
  };
  const fail = (message) => {
    if (onError) onError(message);
  };

  async function begin() {
    if (button.disabled || recording || sending) return;
    if (starting) {
      // A start is already pending: let it serve this press instead of opening a second recorder.
      pressed = true;
      return;
    }
    pressed = true;
    starting = true;
    try {
      const controller = await startRecording({
        maxMs,
        onTick: (remaining) => {
          tick(remaining);
          if (remaining <= 0) end(); // the cap: send what was recorded
        },
      });
      if (!pressed) {
        // Released while the permission prompt was open: nothing to send.
        controller.cancel();
        tick(null);
        return;
      }
      recording = controller;
      button.classList.add("mic-btn--recording");
      if (onLabel) onLabel("Recording... release to send");
      else button.textContent = "Recording... release to send";
    } catch (err) {
      pressed = false;
      console.error(err);
      fail(
        String(err).startsWith("NotAllowedError")
          ? "Microphone permission was denied. Tap a reply instead."
          : "Could not start recording. Tap a reply instead.",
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
    button.classList.remove("mic-btn--recording");
    if (onLabel) onLabel(IDLE_LABEL);
    else button.textContent = IDLE_LABEL;
    tick(null);
    sending = true;
    try {
      const recorded = await controller.stop();
      if (onAudio) await onAudio(recorded);
    } catch (err) {
      console.error(err);
      fail(
        err && err.message === "too_short"
          ? "That was too short. Hold the button while you speak."
          : "Could not send the voice answer. Try again or tap a reply.",
      );
    } finally {
      sending = false;
    }
  }

  button.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    begin();
  });
  for (const name of ["pointerup", "pointerleave", "pointercancel"]) {
    button.addEventListener(name, end);
  }
  button.addEventListener("keydown", (event) => {
    if ((event.key === " " || event.key === "Enter") && !event.repeat) {
      event.preventDefault();
      begin();
    }
  });
  button.addEventListener("keyup", (event) => {
    if (event.key === " " || event.key === "Enter") end();
  });
}
