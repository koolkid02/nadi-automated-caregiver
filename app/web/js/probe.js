// /probe page: record with the microphone, send to POST /api/probe/stt, show what came back.
// DOM is built with createElement/textContent only. Used by the developer on Chrome
// desktop, Android Chrome and iPhone Safari (D-08, D-16).
import { canRecord, startRecording } from "./recorder.js";

const MAX_MS = 15000;
const SENTENCES = {
  en: "Dolo 650, one tablet after food",
  hi: "हाँ, Dolo 650 सही है",
};
const COLUMNS = ["Browser", "MIME", "Size", "Duration", "HTTP", "Status", "Transcript", "Latency"];

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function seconds(ms) {
  return (ms / 1000).toFixed(1) + " s";
}

function kb(bytes) {
  return (bytes / 1024).toFixed(1) + " KB";
}

function cells(row) {
  return [
    row.browser,
    row.mime_full || row.mime,
    kb(row.bytes || 0),
    seconds(row.duration_ms || 0),
    row.http_status == null ? "-" : String(row.http_status),
    row.status === "error" && row.error ? "error: " + row.error : row.status,
    row.transcript || "",
    row.latency_ms == null ? "-" : row.latency_ms + " ms",
  ];
}

function renderTable(container, rows) {
  container.replaceChildren();
  if (rows.length === 0) {
    container.append(el("p", "hint", "No tries yet."));
    return;
  }
  const table = el("table", "table");
  const head = el("tr");
  for (const name of COLUMNS) head.append(el("th", "", name));
  const thead = el("thead");
  thead.append(head);
  const tbody = el("tbody");
  for (const row of [...rows].reverse()) {
    const tr = el("tr");
    for (const text of cells(row)) tr.append(el("td", "", text));
    tbody.append(tr);
  }
  table.append(thead, tbody);
  container.append(table);
}

async function detailOf(response) {
  try {
    const body = await response.json();
    if (body && typeof body.detail === "string") return body.detail;
  } catch (_err) {
    // not JSON; fall through
  }
  return "HTTP " + response.status;
}

function mount(root) {
  const notice = el("div", "notice");
  notice.hidden = true;
  notice.setAttribute("role", "status");

  const field = el("div", "field");
  const label = el("label", "", "Language");
  label.htmlFor = "probe-lang";
  const select = el("select");
  select.id = "probe-lang";
  select.append(new Option("English", "en"), new Option("Hindi", "hi"));
  field.append(label, select);

  const sentence = el("p", "caption");
  const sayLabel = el("span", "muted", "Read this: ");
  const sayText = el("strong");
  sentence.append(sayLabel, sayText);
  const showSentence = () => {
    sayText.textContent = SENTENCES[select.value];
    sentence.lang = select.value;
  };
  select.addEventListener("change", showSentence);
  showSentence();

  const mic = el("button", "mic-btn", "Hold to talk");
  mic.type = "button";
  const countdown = el("span", "countdown", "");
  countdown.setAttribute("aria-live", "off");
  const controls = el("div", "quick-replies");
  controls.append(mic, countdown);

  const message = el("p", "hint");
  message.setAttribute("role", "status");
  const reportLink = el("a", "", "Per-browser GO or FALLBACK report");
  reportLink.href = "/api/probe/stt/report.md";
  reportLink.target = "_blank";
  reportLink.rel = "noopener";
  const tableBox = el("div");

  root.append(notice, field, sentence, controls, message, el("h3", "", "Tries"), tableBox, reportLink);

  const showNotice = (text) => {
    notice.textContent = text;
    notice.hidden = false;
  };

  let probeOn = true;
  async function refresh() {
    const res = await fetch("/api/probe/stt/results");
    if (res.status === 403) {
      probeOn = false;
      mic.disabled = true;
      showNotice(await detailOf(res));
      renderTable(tableBox, []);
      return;
    }
    if (!res.ok) {
      message.textContent = "Could not load results: " + (await detailOf(res));
      return;
    }
    renderTable(tableBox, await res.json());
  }

  if (!canRecord()) {
    mic.disabled = true;
    showNotice("Microphone needs localhost or HTTPS. On a phone, open this page through an HTTPS tunnel.");
  }

  async function upload(result) {
    const form = new FormData();
    form.append("audio", result.blob, "rec." + result.ext);
    form.append("lang", select.value);
    form.append("duration_ms", String(result.durationMs));
    message.textContent = "Sending " + kb(result.blob.size) + " to the server...";
    const res = await fetch("/api/probe/stt", { method: "POST", body: form });
    if (!res.ok) {
      message.textContent = "The server said no: " + (await detailOf(res));
    } else {
      const row = await res.json();
      message.textContent =
        row.status === "ok"
          ? "Heard: " + row.transcript
          : row.status === "no_key"
            ? "Recorded and received (no Sarvam key, so not transcribed)."
            : "Saaras returned an error: " + row.error;
    }
    await refresh();
  }

  // Hold to talk. `pressed` guards against releasing before the microphone has opened.
  let pressed = false;
  let recording = null;
  let starting = false; // true while startRecording is awaiting the microphone permission
  let sending = false; // true while a finished recording is being uploaded

  async function begin() {
    if (!probeOn || mic.disabled || recording || sending) return;
    if (starting) {
      // A start is already pending: let it serve this press instead of opening a second recorder.
      pressed = true;
      return;
    }
    pressed = true;
    starting = true;
    message.textContent = "";
    try {
      const controller = await startRecording({
        maxMs: MAX_MS,
        onTick: (remaining) => {
          countdown.textContent = Math.ceil(remaining / 1000) + " s left";
          if (remaining <= 0) end(); // the 15 s cap: send what was recorded
        },
      });
      if (!pressed) {
        // Released while the permission prompt was open: the microphone is now allowed.
        controller.cancel();
        countdown.textContent = "";
        message.textContent = "Microphone is ready. Hold the button and read the sentence.";
        return;
      }
      recording = controller;
      mic.classList.add("mic-btn--recording");
      mic.textContent = "Recording... release to send";
    } catch (err) {
      pressed = false;
      message.textContent = err && err.name === "NotAllowedError"
        ? "Microphone permission was denied. Allow it for this site and try again."
        : "Could not start recording: " + (err && err.message ? err.message : "unknown error");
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
    sending = true;
    try {
      await upload(await controller.stop());
    } catch (err) {
      message.textContent = err && err.message ? err.message : "Recording failed.";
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

  refresh().catch(() => {
    message.textContent = "Could not reach the server.";
  });
}

const root = document.getElementById("probe-app");
if (root) mount(root);
