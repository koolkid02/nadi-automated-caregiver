// "Your own prescription": take or choose a photo, watch Nadi read it, then the same read-back-and-confirm
// flow the samples use (confirm.js). Every string from the server is untrusted: DOM is built with
// createElement/textContent only.
import { mountConfirm } from "./confirm.js";
import { speak, unlockAudio } from "./voice_io.js";

const POLL_MS = 2500; // D-10: poll every 2-3 s
const HARD_LIMIT_S = 90; // D-10: the user-facing hard timeout (the server enforces it)
const WORKING_LABEL = "Reading your prescription…";

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}

function detailOf(body, fallback) {
  return body && typeof body.detail === "string" ? body.detail : fallback;
}

export function mountUpload(host) {
  host.textContent = "";
  const card = node("section", "card");
  card.append(node("h2", "", "Your own prescription"));
  card.append(node("p", "hint", "Take a photo of the prescription, or choose one. Nadi reads it, then reads every medicine back to you."));

  const input = node("input");
  input.type = "file";
  input.accept = "image/*";
  input.setAttribute("capture", "environment");
  input.hidden = true;
  input.setAttribute("aria-label", "Prescription photo");
  const pick = node("button", "btn btn--primary", "Upload or take a photo");
  pick.type = "button";
  const message = node("div", "status");
  message.setAttribute("aria-live", "polite");
  const working = node("div", "upload-working");
  working.hidden = true;
  const preview = node("img", "rx-photo");
  preview.alt = "The prescription photo you chose";
  preview.hidden = true;
  const barLabel = node("p", "", WORKING_LABEL);
  const bar = node("progress");
  bar.max = HARD_LIMIT_S;
  bar.value = 0;
  bar.setAttribute("aria-label", WORKING_LABEL);
  const seconds = node("span", "hint", "");
  const caption = node("div", "rx-line");
  caption.setAttribute("aria-live", "polite");
  working.append(preview, barLabel, bar, seconds, caption);
  const confirmHost = node("div", "sample-detail");
  card.append(pick, input, message, working, confirmHost);
  host.append(card);

  let latest = 0; // a newer upload (or a reload resume) takes over from an older poll
  let timer = null;
  let objectUrl = null;

  function clearPreviewUrl() {
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = null;
  }

  function stopPolling() {
    if (timer !== null) clearTimeout(timer);
    timer = null;
  }

  function showError(text) {
    stopPolling();
    working.hidden = true;
    pick.disabled = false;
    message.textContent = text;
  }

  function progress(elapsed) {
    const value = Math.min(HARD_LIMIT_S, Math.max(0, Number(elapsed) || 0));
    bar.value = value;
    seconds.textContent = " " + Math.round(value) + " s";
  }

  async function finish(id, mine) {
    const res = await fetch("/api/rx/" + encodeURIComponent(id));
    if (mine !== latest) return;
    const turn = await res.json().catch(() => null);
    if (!res.ok || !turn || !turn.awaiting) {
      showError("Could not open the prescription (error " + res.status + ").");
      return;
    }
    working.hidden = true;
    pick.disabled = false;
    clearPreviewUrl();
    confirmHost.textContent = "";
    mountConfirm(confirmHost, turn, { speak: true });
  }

  async function poll(id, mine) {
    if (mine !== latest) return;
    try {
      const res = await fetch("/api/rx/" + encodeURIComponent(id) + "/extraction");
      if (mine !== latest) return;
      const body = await res.json().catch(() => null);
      if (!res.ok || !body) {
        showError(detailOf(body, "Could not check the reading (error " + res.status + ")."));
        return;
      }
      progress(body.elapsed_s);
      if (body.state === "running") {
        timer = setTimeout(() => poll(id, mine), POLL_MS);
        return;
      }
      stopPolling();
      if (body.state === "done") {
        await finish(id, mine);
        return;
      }
      if (body.state === "failed") {
        working.hidden = true;
        pick.disabled = false;
        message.textContent = "";
        if (Array.isArray(body.say) && body.say.length) {
          message.append(node("p", "notice", body.say.map((s) => s.text).join(" ")));
          speak(body.say, caption);
        } else {
          message.textContent = "I couldn't read the photo.";
        }
        return;
      }
      working.hidden = true; // abandoned: the caregiver started something else
      pick.disabled = false;
    } catch (err) {
      if (mine === latest) showError("Could not reach the server.");
      console.error(err);
    }
  }

  function startWatching(id, mine, says, previewSrc) {
    message.textContent = "";
    confirmHost.textContent = "";
    if (previewSrc) {
      preview.src = previewSrc;
      preview.hidden = false;
    } else {
      preview.hidden = true;
    }
    progress(0);
    working.hidden = false;
    pick.disabled = true;
    if (Array.isArray(says) && says.length) speak(says, caption);
    timer = setTimeout(() => poll(id, mine), POLL_MS);
  }

  async function send(file) {
    const mine = ++latest;
    stopPolling();
    clearPreviewUrl();
    message.textContent = "";
    confirmHost.textContent = "";
    pick.disabled = true;
    const form = new FormData();
    form.append("photo", file);
    try {
      const res = await fetch("/api/rx/upload", { method: "POST", body: form });
      if (mine !== latest) return;
      const body = await res.json().catch(() => null);
      if (res.status === 202 && body && body.prescription_id) {
        objectUrl = URL.createObjectURL(file);
        startWatching(body.prescription_id, mine, body.say, objectUrl);
        return;
      }
      pick.disabled = false;
      if (res.ok && body && typeof body.message === "string") {
        message.append(node("p", "notice", body.message));
        return;
      }
      message.textContent = detailOf(body, "Could not upload the photo (error " + res.status + ").");
    } catch (err) {
      if (mine === latest) {
        pick.disabled = false;
        message.textContent = "Could not reach the server.";
      }
      console.error(err);
    }
  }

  pick.addEventListener("click", () => {
    unlockAudio(); // inside the tap: the "I'm reading" line that follows may play audio
    input.click();
  });
  input.addEventListener("change", () => {
    const file = input.files && input.files[0];
    input.value = ""; // choosing the same photo again must fire another change
    if (file) send(file);
  });

  // A reading still going when the page was reloaded: pick the progress back up.
  const mountedAt = latest;
  fetch("/api/rx/active")
    .then(async (res) => {
      if (res.status !== 200) return;
      const body = await res.json();
      if (latest !== mountedAt || body.status !== "extracting") return; // a new upload already took over
      const mine = ++latest;
      const photo = body.view && body.view.photo_url;
      startWatching(body.prescription_id, mine, null, photo);
    })
    .catch((err) => console.error(err));
}
