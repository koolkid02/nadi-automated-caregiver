// Browser recording shared by the /probe page and the phone (D-08).
// MediaRecorder format ladder: webm/opus (Chrome, Edge, Android), then ogg/opus
// (Firefox), then mp4 (Safari before 18.4). The recording is capped at 15 s.

const LADDER = [
  { mimeType: "audio/webm;codecs=opus", ext: "webm" },
  { mimeType: "audio/ogg;codecs=opus", ext: "ogg" },
  { mimeType: "audio/mp4", ext: "m4a" },
];
const TICK_MS = 250;
export const SPEECH_THRESHOLD = 0.012; // the quietest level that counts as speech (the noise floor can raise it)
export const MIN_CLIP_MS = 300; // a shorter clip is never uploaded: Saaras answers it with a 400
const POLL_MS = 50;

// The blob's base type and the file extension that match each other, whatever the recorder reports (it may carry
// ;codecs= or say video/webm): "audio/webm;codecs=opus" is sent as audio/webm and rec.webm, never a mismatched pair.
function describe(reported, fallback) {
  const type = String(reported || fallback.mimeType).split(";")[0].trim().toLowerCase();
  if (type.includes("webm")) return { type: "audio/webm", ext: "webm" };
  if (type.includes("ogg")) return { type: "audio/ogg", ext: "ogg" };
  if (type.includes("mp4") || type.includes("m4a") || type.includes("aac")) return { type: "audio/mp4", ext: "m4a" };
  return { type: fallback.mimeType.split(";")[0], ext: fallback.ext };
}

function median(values) {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted.length ? sorted[Math.floor(sorted.length / 2)] : 0;
}

export function pickMimeType() {
  if (!window.MediaRecorder || typeof MediaRecorder.isTypeSupported !== "function") return null;
  for (const option of LADDER) {
    if (MediaRecorder.isTypeSupported(option.mimeType)) return { ...option };
  }
  return null;
}

// getUserMedia only works on localhost or HTTPS (a secure context).
export function canRecord() {
  return Boolean(
    window.isSecureContext &&
      navigator.mediaDevices &&
      navigator.mediaDevices.getUserMedia &&
      window.MediaRecorder,
  );
}

function stopTracks(stream) {
  for (const track of stream.getTracks()) track.stop();
}

// Opens the microphone and starts recording. Returns a controller:
//   stop()   resolves {blob, mimeType, ext, durationMs}; rejects if nothing was recorded
//   cancel() discards the recording
// onTick(remainingMs) is called every 250 ms; the recording stops itself at maxMs.
// endpoint (optional, hands-free): { silenceMs = 700, noSpeechMs = 7000, onSpeechEnd, onNoSpeech } watches the
// microphone level with an AnalyserNode: onSpeechEnd fires once after speech and silenceMs of quiet, onNoSpeech once
// when no speech began within noSpeechMs. Optional: onLevel(rms) every 50 ms and onSpeechStart() once, for a live meter. If the analyser cannot be made the recording just runs up to maxMs.
export async function startRecording({ maxMs = 15000, onTick, endpoint } = {}) {
  const picked = pickMimeType();
  if (!picked) throw new Error("This browser cannot record audio in webm, ogg or mp4.");
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  // From here on the microphone is open: any failure before the recorder is running must
  // release it, or the browser's recording indicator stays on (review WR-07).
  let recorder;
  try {
    recorder = new MediaRecorder(stream, { mimeType: picked.mimeType });
  } catch (err) {
    stopTracks(stream);
    throw err;
  }
  const chunks = [];
  const startedAt = performance.now();
  let cancelled = false;
  let ticker = null;
  let autoStop = null;
  let level = null; // the end-of-speech poll and its AudioContext, when endpoint is given

  const stopLevel = () => {
    if (!level) return;
    clearInterval(level.timer);
    try {
      level.source.disconnect();
      level.context.close();
    } catch (err) {
      console.warn("level meter close", err);
    }
    level = null;
  };

  recorder.addEventListener("dataavailable", (event) => {
    if (event.data && event.data.size > 0) chunks.push(event.data);
  });

  const finished = new Promise((resolve, reject) => {
    recorder.addEventListener("stop", () => {
      clearInterval(ticker);
      clearTimeout(autoStop);
      stopLevel();
      stopTracks(stream);
      if (cancelled) {
        reject(new Error("cancelled"));
        return;
      }
      if (chunks.length === 0) {
        reject(new Error("Nothing was recorded."));
        return;
      }
      const durationMs = Math.min(Math.round(performance.now() - startedAt), maxMs);
      if (durationMs < MIN_CLIP_MS) {
        reject(new Error("too_short"));
        return;
      }
      const sent = describe(recorder.mimeType, picked);
      const blob = new Blob(chunks, { type: sent.type });
      resolve({ blob, mimeType: sent.type, ext: sent.ext, durationMs });
    });
    recorder.addEventListener("error", () => {
      clearInterval(ticker);
      clearTimeout(autoStop);
      stopLevel();
      stopTracks(stream);
      reject(new Error("The recorder failed."));
    });
  });
  // A cancelled or failed recording is reported to the caller of stop(); avoid an
  // unhandled-rejection warning when nobody called stop().
  finished.catch(() => {});

  const stopRecorder = () => {
    if (recorder.state !== "inactive") recorder.stop();
  };

  try {
    recorder.start();
  } catch (err) {
    stopTracks(stream);
    throw err;
  }
  if (onTick) {
    onTick(maxMs);
    ticker = setInterval(() => {
      onTick(Math.max(0, maxMs - (performance.now() - startedAt)));
    }, TICK_MS);
  }
  autoStop = setTimeout(stopRecorder, maxMs);
  if (endpoint) level = watchLevel(stream, endpoint);

  return {
    stop() {
      stopRecorder();
      return finished;
    },
    cancel() {
      cancelled = true;
      stopRecorder();
    },
  };
}

// Polls the microphone level every 50 ms. The noise floor is the median level of the first 300 ms; speech is a level
// of at least max(SPEECH_THRESHOLD, 3 x floor) for 150 ms in total; after speech, silenceMs below the threshold ends it.
function watchLevel(stream, { silenceMs = 700, noSpeechMs = 7000, onSpeechEnd, onNoSpeech, onLevel, onSpeechStart }) {
  try {
    const Context = window.AudioContext || window.webkitAudioContext;
    const context = new Context();
    if (context.state === "suspended") context.resume().catch(() => {});
    const source = context.createMediaStreamSource(stream);
    const analyser = context.createAnalyser();
    analyser.fftSize = 1024;
    source.connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    const startedAt = performance.now();
    const floorLevels = [];
    let threshold = null;
    let loudMs = 0;
    let spoke = false;
    let quietSince = null;
    let done = false;
    const state = { context, source, timer: null };
    state.timer = setInterval(() => {
      if (done) return;
      analyser.getFloatTimeDomainData(samples);
      let sum = 0;
      for (const v of samples) sum += v * v;
      const rms = Math.sqrt(sum / samples.length);
      const elapsed = performance.now() - startedAt;
      if (onLevel) onLevel(rms);
      if (threshold === null) {
        floorLevels.push(rms);
        if (elapsed >= 300) threshold = Math.max(SPEECH_THRESHOLD, 3 * median(floorLevels));
        return;
      }
      if (!spoke) {
        if (rms >= threshold) loudMs += POLL_MS;
        if (loudMs >= 150) {
          spoke = true;
          if (onSpeechStart) onSpeechStart();
        } else if (elapsed >= noSpeechMs) {
          done = true;
          if (onNoSpeech) onNoSpeech();
        }
        return;
      }
      if (rms >= threshold) {
        quietSince = null;
      } else {
        if (quietSince === null) quietSince = performance.now();
        if (performance.now() - quietSince >= silenceMs) {
          done = true;
          if (onSpeechEnd) onSpeechEnd();
        }
      }
    }, POLL_MS);
    return state;
  } catch (err) {
    console.warn("End-of-speech detection is not available; the recording runs to its limit.", err);
    return null;
  }
}
