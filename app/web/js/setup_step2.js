// Setup step 2: add the prescription (photo, upload, a sample in demo mode, or typed) and show what Nadi read.
// Uses the existing Phase 2 routes: POST /api/rx/upload, GET /api/rx/{id}/extraction, GET /api/rx/{id},
// POST /api/rx/{id}/type-instead and the typed list POST /api/setup/typed. Step 3 confirms each medicine.
// Built with el() / textContent only. The result is shared with step 3 as window.NadiSetup.rx = { turn }.
import { el, button, fetchJson } from "./cg_common.js";
import { unlockAudio } from "./voice_io.js";

const NS = (window.NadiSetup = window.NadiSetup || {});
NS.rx = NS.rx || { turn: null };

const POLL_MS = 2000;
const HARD_LIMIT_S = 90;
const SVG_NS = "http://www.w3.org/2000/svg";

// ---------- how a card is shown: bare name, strength once, plain timing ----------

/** "Dolo 650" -> "Dolo": the strength is shown once, next to the name, never inside it. */
export function bareName(title) {
  const base = String(title || "").replace(/\s+\d+(?:[.,]\d+)?\s*(?:mg|mcg|g|ml|iu)?\s*$/i, "").trim();
  return base || String(title || "").trim();
}

export function strengthText(card) {
  const f = card.fields && card.fields.strength;
  const shown = f && f.value !== null && f.value !== undefined && f.display !== "not read" ? String(f.display || "").trim() : "";
  if (!shown) return "";
  return /^\d+(?:[.,]\d+)?$/.test(shown) ? shown + " mg" : shown;
}

const PARTS_3 = ["morning", "afternoon", "night"];
const PARTS_4 = ["morning", "afternoon", "evening", "night"];

export function timingText(card) {
  const f = card.fields || {};
  if (card.is_sos) return "Only when needed";
  if (card.unsupported_reason) return "Not scheduled";
  const code = f.pattern && typeof f.pattern.value === "string" ? f.pattern.value : "";
  const parts = code.split("-");
  let when = "";
  if (/^\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?){2,3}$/.test(code)) {
    const names = parts.length === 4 ? PARTS_4 : PARTS_3;
    when = parts
      .map((n, i) => (Number(n) > 0 ? (Number(n) === 1 ? "1 " : n + " ") + names[i] : ""))
      .filter(Boolean)
      .join(", ");
  } else if (code) {
    when = code;
  }
  const food = f.food && f.food.value === "AC" ? "before food" : f.food && f.food.value === "PC" ? "after food" : "";
  return [when || "Timing not read", food].filter(Boolean).join(" · ");
}

export function needsCheck(card) {
  if (card.match_tier !== "exact" || card.unsupported_reason) return true;
  return Object.values(card.fields || {}).some((f) => f && f.doubtful);
}

function icon() {
  const svg = document.createElementNS(SVG_NS, "svg");
  for (const [k, v] of Object.entries({ width: 40, height: 40, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 1.6, "aria-hidden": "true" })) svg.setAttribute(k, String(v));
  const rect = document.createElementNS(SVG_NS, "rect");
  for (const [k, v] of Object.entries({ x: 3, y: 7, width: 18, height: 13, rx: 2 })) rect.setAttribute(k, String(v));
  const circle = document.createElementNS(SVG_NS, "circle");
  for (const [k, v] of Object.entries({ cx: 12, cy: 13.5, r: 3.5 })) circle.setAttribute(k, String(v));
  const path = document.createElementNS(SVG_NS, "path");
  path.setAttribute("d", "M8 7l1.5-3h5L16 7");
  svg.append(rect, circle, path);
  return svg;
}

function detail(data, fallback) {
  return data && typeof data.detail === "string" && data.detail ? data.detail : fallback;
}

// ---------- the step ----------

let active = null;

NS.step2 = {
  mount(container, ctx) {
    const run = { id: 0, timer: null, objectUrl: null }; // a newer upload takes over from an older poll
    let typedOpen = false;
    let error = "";

    const stage = el("section", "cg-card setup-capture"); // the dark photo area
    const actions = el("div", "setup-actions");
    const status = el("div", "setup-card-slot");
    const readSlot = el("div", "setup-card-slot");
    const noteSlot = el("div", "setup-card-slot");
    const typedSlot = el("div", "setup-card-slot");
    const errorLine = el("p", "setup-form-error", "", { role: "alert" });
    const nextBtn = el("button", "setup-primary", "Next: check each medicine", { type: "button" });
    const typeLink = el("button", "setup-link", "Type medicines instead", { type: "button" });
    nextBtn.addEventListener("click", () => {
      unlockAudio(); // inside the tap, so step 3's optional "Read it to me" can play
      ctx.goNext();
    });
    typeLink.addEventListener("click", () => {
      typedOpen = !typedOpen;
      drawTyped();
    });

    const takeInput = el("input", "setup-file", null, { type: "file", accept: "image/*", capture: "environment", "aria-label": "Take a photo of the prescription", hidden: "" });
    const pickInput = el("input", "setup-file", null, { type: "file", accept: "image/*,application/pdf", "aria-label": "Upload a photo of the prescription", hidden: "" });
    const takeBtn = button("Take photo", () => takeInput.click());
    const pickBtn = button("Upload", () => pickInput.click(), "secondary");
    for (const input of [takeInput, pickInput]) {
      input.addEventListener("change", () => {
        const file = input.files && input.files[0];
        input.value = "";
        if (file) send(file);
      });
    }
    actions.append(takeBtn, pickBtn, takeInput, pickInput);

    function setBusy(on) {
      for (const b of [takeBtn, pickBtn, nextBtn, typeLink]) b.disabled = on;
    }
    function showError(message) {
      error = message || "";
      errorLine.textContent = error;
    }
    function stopPolling() {
      if (run.timer !== null) clearTimeout(run.timer);
      run.timer = null;
    }
    function clearPreview() {
      if (run.objectUrl) URL.revokeObjectURL(run.objectUrl);
      run.objectUrl = null;
    }

    function drawStage(previewSrc) {
      stage.replaceChildren();
      if (previewSrc) {
        stage.append(el("img", "setup-photo", null, { src: previewSrc, alt: "The prescription photo you chose" }));
      } else {
        stage.append(icon(), el("span", "setup-capture-title", "Photo of prescription"), el("span", "setup-capture-sub", "Flat, good light, all of it in frame"));
      }
    }

    // ---- what Nadi read ----

    function drawRead() {
      const turn = NS.rx.turn;
      const cards = turn && turn.view && Array.isArray(turn.view.medicines) ? turn.view.medicines.filter((m) => m.status !== "removed") : [];
      noteSlot.replaceChildren();
      if (!cards.length) {
        readSlot.replaceChildren();
        return;
      }
      const box = el("section", "cg-card setup-card");
      const head = el("div", "setup-row-between");
      head.append(el("h2", "setup-h2", `Nadi read ${cards.length} medicine${cards.length === 1 ? "" : "s"}`));
      const line = turn.view.provenance && turn.view.provenance.line;
      if (line) head.append(el("span", "setup-note", line));
      box.append(head);
      for (const card of cards) {
        const row = el("div", "setup-med");
        const text = el("div", "setup-med-text");
        const strength = strengthText(card);
        text.append(el("div", "setup-med-name", [bareName(card.title), strength].filter(Boolean).join(" ")));
        text.append(el("div", "setup-med-when", timingText(card)));
        const check = needsCheck(card);
        row.append(text, el("span", "setup-flag " + (check ? "check" : "clear"), check ? "Check this" : "Clear"));
        box.append(row);
      }
      readSlot.replaceChildren(box);
      noteSlot.replaceChildren(el("div", "setup-warnbox", "Nadi only reads. It does not decide doses. Anything unclear stays unconfirmed until you check it."));
    }

    function takeTurn(turn) {
      NS.rx.turn = turn;
      showError("");
      typedOpen = false;
      drawTyped();
      status.replaceChildren();
      drawRead();
    }

    // ---- upload and reading ----

    async function send(file) {
      const mine = ++run.id;
      stopPolling();
      clearPreview();
      showError("");
      status.replaceChildren();
      setBusy(true);
      run.objectUrl = URL.createObjectURL(file);
      drawStage(run.objectUrl);
      const form = new FormData();
      form.append("photo", file); // the multipart field the upload route reads (raw fetch: fetchJson would JSON-encode a FormData)
      try {
        const res = await fetch("/api/rx/upload", { method: "POST", body: form });
        if (mine !== run.id) return;
        const body = await res.json().catch(() => null);
        if (res.status === 202 && body && body.prescription_id) {
          reading(body.prescription_id, mine, 0);
          return;
        }
        setBusy(false);
        if (res.ok && body && body.status === "sample" && body.turn && body.turn.awaiting) {
          clearPreview();
          drawStage(null);
          takeTurn(body.turn); // no key, but the photo is exactly a recorded sample
          return;
        }
        if (res.ok && body && typeof body.message === "string") {
          showError(body.message);
          offerSamples();
          return;
        }
        showError(detail(body, `Could not upload the photo (error ${res.status}).`));
      } catch {
        if (mine === run.id) {
          setBusy(false);
          showError("Could not reach the server.");
        }
      }
    }

    function reading(rxId, mine, elapsed) {
      status.replaceChildren(el("p", "setup-note", `Reading your prescription... ${Math.round(elapsed)} s`, { role: "status" }));
      run.timer = setTimeout(() => poll(rxId, mine), POLL_MS);
    }

    async function poll(rxId, mine) {
      if (mine !== run.id || !container.isConnected) return;
      const res = await fetchJson("/api/rx/" + encodeURIComponent(rxId) + "/extraction");
      if (mine !== run.id) return;
      if (!res.ok || !res.data) {
        setBusy(false);
        showError(res.error);
        return;
      }
      const body = res.data;
      if (body.state === "running") {
        if (body.elapsed_s > HARD_LIMIT_S + 10) {
          setBusy(false);
          showError("Reading is taking too long. Try again, or type the medicines.");
          return;
        }
        reading(rxId, mine, body.elapsed_s);
        return;
      }
      setBusy(false);
      if (body.state === "done") {
        const turn = await fetchJson("/api/rx/" + encodeURIComponent(rxId));
        if (mine !== run.id) return;
        if (turn.ok && turn.data && turn.data.awaiting) {
          clearPreview();
          takeTurn(turn.data);
        } else {
          showError(turn.error);
        }
        return;
      }
      if (body.state === "failed") {
        const says = Array.isArray(body.say) ? body.say.map((s) => s.text).join(" ") : "";
        showError(says || "Nadi could not read the photo.");
        const row = el("div", "setup-actions");
        row.append(button("Retake photo", () => takeInput.click()), button("Type the medicines", () => typeInstead(rxId), "secondary"));
        status.replaceChildren(row);
      }
    }

    async function typeInstead(rxId) {
      setBusy(true);
      const res = await fetchJson("/api/rx/" + encodeURIComponent(rxId) + "/type-instead", { method: "POST" });
      setBusy(false);
      if (res.ok && res.data && res.data.awaiting) {
        typedOpen = true;
        drawTyped();
        status.replaceChildren(el("p", "setup-note", "Type the medicines below, one per line."));
        return;
      }
      showError(res.error);
    }

    // ---- demo mode: the sample prescriptions ----

    async function offerSamples() {
      const res = await fetchJson("/api/samples");
      if (!res.ok || !res.data || !Array.isArray(res.data.samples)) return;
      const tiles = res.data.samples.filter((s) => s.has_fixture);
      if (!tiles.length) return;
      const box = el("section", "cg-card setup-card");
      box.append(el("h2", "setup-h2", "Try a sample prescription"));
      const row = el("div", "setup-chips");
      for (const tile of tiles) {
        row.append(button(tile.label, () => startSample(tile.id), "secondary"));
      }
      box.append(row);
      status.replaceChildren(box);
    }

    async function startSample(sampleId) {
      setBusy(true);
      showError("");
      const res = await fetchJson("/api/rx/sample/" + encodeURIComponent(sampleId), { method: "POST" });
      setBusy(false);
      if (res.ok && res.data && res.data.awaiting) {
        clearPreview();
        drawStage(null);
        takeTurn(res.data);
        return;
      }
      showError(res.error);
    }

    // ---- typed medicines ----

    function drawTyped() {
      if (!typedOpen) {
        typedSlot.replaceChildren();
        typeLink.textContent = "Type medicines instead";
        return;
      }
      typeLink.textContent = "Hide typing";
      const box = el("section", "cg-card setup-card");
      box.append(el("h2", "setup-h2", "Type the medicines"));
      const area = el("textarea", "setup-input setup-textarea", null, { rows: "4", maxlength: "1000", "aria-label": "Medicines, one per line", placeholder: "Dolo 650 1-0-1 after food 5 days" });
      const go = button("Read these", async () => {
        const text = area.value.trim();
        if (!text) {
          showError("Type at least one medicine.");
          return;
        }
        setBusy(true);
        showError("");
        const res = await fetchJson("/api/setup/typed", { method: "POST", body: { text } });
        setBusy(false);
        if (res.ok && res.data && res.data.awaiting) {
          takeTurn(res.data);
          return;
        }
        showError(res.error);
      });
      box.append(el("p", "setup-note", "One medicine per line. Add the strength, when and for how long if you know them. Nadi asks about the rest."), area, go);
      typedSlot.replaceChildren(box);
    }

    // ---- assemble ----

    drawStage(null);
    drawTyped();
    drawRead();
    container.append(stage, actions, status, errorLine, readSlot, noteSlot, typedSlot, nextBtn, typeLink);
    active = { run, showError };

    // A reading still going when the page was reloaded: pick the progress back up.
    if (!NS.rx.turn) {
      fetch("/api/rx/active")
        .then(async (res) => {
          if (res.status !== 200) return;
          const body = await res.json();
          if (!container.isConnected || NS.rx.turn) return;
          if (body.status === "extracting") {
            setBusy(true);
            reading(body.prescription_id, ++run.id, 0);
          } else if (body.awaiting && body.status === "confirming" && body.view && Array.isArray(body.view.medicines)) {
            takeTurn(body);
          }
        })
        .catch(() => {});
    }
  },

  validate() {
    const turn = NS.rx.turn;
    const count = turn && turn.view && Array.isArray(turn.view.medicines) ? turn.view.medicines.length : 0;
    if (count > 0) return true;
    if (active) active.showError("Add the prescription first: take a photo, upload one, or type the medicines.");
    return false;
  },
};
