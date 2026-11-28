// Browser recording shared by the /probe page and the phone (D-08).
// MediaRecorder format ladder: webm/opus (Chrome, Edge, Android), then ogg/opus
// (Firefox), then mp4 (Safari before 18.4). The recording is capped at 15 s.

const LADDER = [
  { mimeType: "audio/webm;codecs=opus", ext: "webm" },
  { mimeType: "audio/ogg;codecs=opus", ext: "ogg" },
  { mimeType: "audio/mp4", ext: "m4a" },
];
const TICK_MS = 250;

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
export async function startRecording({ maxMs = 15000, onTick } = {}) {
  const picked = pickMimeType();
  if (!picked) throw new Error("This browser cannot record audio in webm, ogg or mp4.");
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true },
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

  recorder.addEventListener("dataavailable", (event) => {
    if (event.data && event.data.size > 0) chunks.push(event.data);
  });

  const finished = new Promise((resolve, reject) => {
    recorder.addEventListener("stop", () => {
      clearInterval(ticker);
      clearTimeout(autoStop);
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
      // Keep the recorder's own type (it may carry ;codecs=) so the server can log it.
      const blob = new Blob(chunks, { type: recorder.mimeType || picked.mimeType });
      resolve({ blob, mimeType: blob.type, ext: picked.ext, durationMs });
    });
    recorder.addEventListener("error", () => {
      clearInterval(ticker);
      clearTimeout(autoStop);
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
