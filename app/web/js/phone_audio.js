// Sounds of the simulated phone, all made with WebAudio (no audio files): the two-tone ring, the keypad tones and a
// microphone level meter. Browsers block sound until the page has had a tap, so enableSound() runs on the first tap.

const FLAG = "nadi_phone_sound";
const RING_CYCLE_MS = 3000; // two short rings, then a pause
const RING_HZ = [440, 480];
const DTMF = {
  1: [697, 1209], 2: [697, 1336], 3: [697, 1477],
  4: [770, 1209], 5: [770, 1336], 6: [770, 1477],
  7: [852, 1209], 8: [852, 1336], 9: [852, 1477],
  "*": [941, 1209], 0: [941, 1336], "#": [941, 1477],
};

let ctx = null;
let ringTimer = null;
let vibrateTimer = null;
const live = new Set(); // oscillators still sounding, so stopRing can cut them

function remember() {
  try {
    sessionStorage.setItem(FLAG, "1");
  } catch (err) {
    /* storage can be blocked: the gate just shows again */
  }
}

export function soundWasEnabled() {
  try {
    return sessionStorage.getItem(FLAG) === "1";
  } catch (err) {
    return false;
  }
}

// Must run inside a tap. Returns true when the browser lets us make sound.
export function enableSound() {
  try {
    if (!ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return false;
      ctx = new AC();
    }
    if (ctx.state === "suspended") ctx.resume();
    remember();
  } catch (err) {
    console.error(err);
    return false;
  }
  return ctx.state !== "closed";
}

export function soundReady() {
  return Boolean(ctx) && ctx.state === "running";
}

function tone(freqs, at, seconds, gain = 0.12) {
  const out = ctx.createGain();
  out.gain.setValueAtTime(0, at);
  out.gain.linearRampToValueAtTime(gain, at + 0.02);
  out.gain.setValueAtTime(gain, at + seconds - 0.03);
  out.gain.linearRampToValueAtTime(0, at + seconds);
  out.connect(ctx.destination);
  for (const hz of freqs) {
    const osc = ctx.createOscillator();
    osc.type = "sine";
    osc.frequency.value = hz;
    osc.connect(out);
    osc.start(at);
    osc.stop(at + seconds + 0.02);
    live.add(osc);
    osc.onended = () => live.delete(osc);
  }
}

function ringOnce() {
  if (!ctx || ctx.state !== "running") return; // silent until the first tap; the next cycle tries again
  const t = ctx.currentTime + 0.02;
  tone(RING_HZ, t, 0.4);
  tone(RING_HZ, t + 0.6, 0.4);
}

// Loops until stopRing(). Also vibrates where the device can.
export function startRing() {
  stopRing();
  ringOnce();
  ringTimer = setInterval(ringOnce, RING_CYCLE_MS);
  const buzz = () => {
    try {
      if (navigator.vibrate) navigator.vibrate([400, 200, 400]);
    } catch (err) {
      /* vibration is optional */
    }
  };
  buzz();
  vibrateTimer = setInterval(buzz, RING_CYCLE_MS);
}

export function stopRing() {
  if (ringTimer) clearInterval(ringTimer);
  if (vibrateTimer) clearInterval(vibrateTimer);
  ringTimer = null;
  vibrateTimer = null;
  for (const osc of live) {
    try {
      osc.stop();
    } catch (err) {
      /* already stopped */
    }
  }
  live.clear();
  try {
    if (navigator.vibrate) navigator.vibrate(0);
  } catch (err) {
    /* vibration is optional */
  }
}

// A keypad press: the standard two-tone for the digit. The keypad has no function in this demo.
export function dtmf(key) {
  const pair = DTMF[key];
  if (!pair || !ctx || ctx.state !== "running") return;
  tone(pair, ctx.currentTime + 0.01, 0.15, 0.1);
}
