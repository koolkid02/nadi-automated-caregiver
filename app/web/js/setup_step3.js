// Setup step 3: check each medicine on ONE tap-first review screen, save the schedule, then count the tablets in stock.
// Caregiver confirm is tap-first; voice is for patient calls and Ask Nadi. There is no microphone here. "Read it to me"
// only plays Nadi's read-back of one medicine. Routes: GET /api/rx/{id}, POST /api/rx/{id}/medicines/{mid}/review,
// GET /api/rx/{id}/medicines/{mid}/read, POST /api/rx/{id}/review-save, GET/PUT /api/setup/stock.
// The prescription comes from step 2 (window.NadiSetup.rx.turn). Built with el() / textContent only.
import { el, button, fetchJson } from "./cg_common.js";
import { speak, stopSpeaking, unlockAudio } from "./voice_io.js";
import { bareName, strengthText } from "./setup_step2.js";

const NS = (window.NadiSetup = window.NadiSetup || {});
NS.rx = NS.rx || { turn: null };

let active = null;

const MEAL_WORD = { breakfast: "morning", lunch: "noon", dinner: "evening", bedtime: "bedtime" };
const MEAL_CHIPS = [["breakfast", "Morning"], ["lunch", "Noon"], ["dinner", "Evening"], ["bedtime", "Bedtime"]];
const FOOD_CHIPS = [["AC", "Before food"], ["PC", "After food"], ["none", "No rule"]];
const DAY_CHIPS = [["5", "5 days"], ["7", "7 days"], ["10", "10 days"], ["14", "14 days"], ["30", "30 days"], ["ongoing", "Ongoing"]];
const FIELD_LABEL = { brand: "Name", strength: "Strength", form: "Form", pattern: "Timing", dose_count: "Dose", food: "Food", duration_days: "Days" };
const NOT_SCHEDULED = "Not scheduled: Nadi won't call for this. Ask the doctor or pharmacist.";

function rxUrl(turn, tail = "") {
  return "/api/rx/" + encodeURIComponent(turn.prescription_id) + tail;
}

// ---------- words for a card (pure, exported for the tests that read this source) ----------

export function foodWords(value) {
  const v = value === null || value === undefined ? "" : String(value).trim();
  if (v === "AC") return "before food";
  if (v === "PC") return "after food";
  return "no food rule";
}

function tablets(n) {
  const x = Number(n);
  if (x === 0.5) return "half a tablet";
  if (x === 1) return "1 tablet";
  return `${Number.isInteger(x) ? x : String(n)} tablets`;
}

function joinWords(words) {
  if (words.length <= 1) return words.join("");
  return words.slice(0, -1).join(", ") + " and " + words[words.length - 1];
}

export function doseWords(card) {
  if (card.is_sos) return "Only when needed";
  if (card.unsupported_reason) return "Not scheduled";
  const slots = card.slots || [];
  if (!slots.length) return "Timing not read";
  const same = slots.every((s) => s.count === slots[0].count);
  if (same) {
    const when = slots.length === 1 && slots[0].meal === "bedtime" ? "at bedtime" : joinWords(slots.map((s) => MEAL_WORD[s.meal] || s.meal));
    return `${tablets(slots[0].count)} · ${when}`;
  }
  return slots.map((s) => `${tablets(s.count)} ${s.meal === "bedtime" ? "at bedtime" : MEAL_WORD[s.meal] || s.meal}`).join(", ");
}

export function daysWords(card) {
  const f = card.fields.duration_days;
  if (card.is_sos || card.unsupported_reason) return "";
  if (!f || f.value === null || f.value === undefined || f.value === "") return "days not read";
  if (f.value === "ongoing") return "ongoing";
  return Number(f.value) === 1 ? "1 day" : `${f.value} days`;
}

function fieldWords(name, value) {
  if (name === "food") return foodWords(value);
  if (name === "duration_days") return value === "ongoing" ? "ongoing" : `${value} days`;
  if (name === "strength") return /^\d+(?:[.,]\d+)?$/.test(String(value)) ? `${value} mg` : String(value);
  return String(value);
}

function same(name, printed, value) {
  const a = String(printed ?? "").trim().toLowerCase().replace(/\s*mg$/, "");
  const b = String(value ?? "").trim().toLowerCase().replace(/\s*mg$/, "");
  if (name === "food") return foodWords(printed) === foodWords(value);
  return a === b;
}

/** The "Printed: ..." lines of a card: every doubtful field, and every field now different from what the photo said. */
export function printedLines(card) {
  const out = [];
  for (const name of ["brand", "strength", "form", "pattern", "dose_count", "food", "duration_days"]) {
    const f = card.fields[name];
    if (!f) continue;
    const has = f.printed !== null && f.printed !== undefined && f.printed !== "";
    const differs = has && !same(name, f.printed, f.value) && f.value !== undefined;
    if (!(f.doubtful || differs)) continue;
    out.push({ name, doubt: Boolean(f.doubtful), text: has ? fieldWords(name, f.printed) : "not read", acceptable: f.value !== null && f.value !== undefined && f.value !== "" });
  }
  return out;
}

function nameOf(card) {
  return [bareName(card.title), strengthText(card)].filter(Boolean).join(" ");
}

function scheduled(card) {
  return !card.is_sos && !card.unsupported_reason;
}

NS.step3 = {
  mount(container, ctx) {
    stopSpeaking();
    const state = { busy: false, saved: false, stock: null, stockError: "", editing: null, timing: [], typed: { strength: "", days: "" }, notes: {}, enlarged: false, photoBroken: false };
    const errorLine = el("p", "setup-form-error", "", { role: "alert" });
    const body = el("div", "setup-stack");
    container.append(body, errorLine);
    active = { state, errorLine };

    const turn = () => NS.rx.turn;
    const cards = () => (turn() && turn().view && turn().view.medicines ? turn().view.medicines.filter((m) => m.status !== "removed") : []);
    const showError = (message) => {
      errorLine.textContent = message || "";
    };

    function setBusy(on) {
      state.busy = on;
      for (const b of body.querySelectorAll("button, input")) b.disabled = on;
    }

    function failure(res) {
      const errors = res.data && res.data.errors;
      if (errors && typeof errors === "object") return Object.values(errors).join(" ");
      return res.error;
    }

    // ---- talking to the server ----

    async function refresh(message) {
      const res = await fetchJson(rxUrl(turn()));
      if (res.ok && res.data && res.data.view) NS.rx.turn = res.data;
      state.busy = false;
      draw();
      showError(message || (res.ok ? "" : res.error));
    }

    async function act(card, action, extra = {}) {
      const t = turn();
      setBusy(true);
      showError("");
      const res = await fetchJson(rxUrl(t, `/medicines/${encodeURIComponent(card.id)}/review`), {
        method: "POST",
        body: { action, expected_version: t.version, ...extra },
      });
      if (res.status === 409) {
        await refresh("That screen was out of date. Here is where Nadi is now.");
        return false;
      }
      if (!res.ok || !res.data || !res.data.view) {
        setBusy(false);
        showError(failure(res));
        return false;
      }
      NS.rx.turn = res.data;
      state.busy = false;
      draw();
      return true;
    }

    const setField = (card, fields) => act(card, "set", { fields });

    async function saveSchedule() {
      const t = turn();
      setBusy(true);
      showError("");
      const res = await fetchJson(rxUrl(t, "/review-save"), { method: "POST", body: { expected_version: t.version } });
      if (res.status === 409) {
        await refresh(res.error || "That screen was out of date. Here is where Nadi is now.");
        return;
      }
      if (!res.ok || !res.data) {
        setBusy(false);
        showError(failure(res));
        return;
      }
      NS.rx.turn = res.data;
      state.saved = true;
      state.busy = false;
      draw();
      loadStock();
    }

    async function readIt(card) {
      unlockAudio();
      state.notes[card.id] = "Getting it ready...";
      draw();
      const res = await fetchJson(rxUrl(turn(), `/medicines/${encodeURIComponent(card.id)}/read`));
      if (!res.ok || !res.data || !Array.isArray(res.data.say)) {
        state.notes[card.id] = "Reading aloud is not available right now.";
        draw();
        return;
      }
      if (!res.data.say.length) {
        state.notes[card.id] = "There is nothing to read for this one yet.";
        draw();
        return;
      }
      delete state.notes[card.id];
      draw();
      const caption = body.querySelector(`[data-read="${card.id}"]`);
      if (caption) speak(res.data.say, caption).catch(() => {});
    }

    // ---- stock ----

    async function loadStock() {
      const res = await fetchJson("/api/setup/stock");
      state.stock = res.ok && res.data ? res.data.medicines.map((m) => ({ ...m, value: m.stock_left === null || m.stock_left === undefined ? "" : String(m.stock_left) })) : [];
      state.stockError = res.ok ? "" : res.error;
      draw();
    }

    async function saveStock() {
      const items = [];
      for (const row of state.stock || []) {
        const raw = String(row.value).trim();
        if (raw === "") continue;
        const n = Number(raw);
        if (!Number.isFinite(n) || n < 0 || n > 100000) {
          showError(`Enter a number of tablets for ${row.name} (0 or more), or leave it empty.`);
          return false;
        }
        items.push({ medicine_id: row.id, stock_left: n });
      }
      if (!items.length) return true;
      setBusy(true);
      const res = await fetchJson("/api/setup/stock", { method: "PUT", body: { items } });
      setBusy(false);
      if (!res.ok) {
        showError(res.error);
        return false;
      }
      return true;
    }

    // ---- drawing the review ----

    function chip(label, on, onClick) {
      const b = el("button", "setup-chip" + (on ? " on" : ""), label, { type: "button", "aria-pressed": on ? "true" : "false" });
      b.addEventListener("click", onClick);
      return b;
    }

    function typedRow(label, key, placeholder, apply) {
      const input = el("input", "setup-input", null, { type: "text", maxlength: "20", "aria-label": label, placeholder });
      input.value = state.typed[key];
      input.addEventListener("input", () => {
        state.typed[key] = input.value;
      });
      const send = () => {
        const v = input.value.trim();
        if (v) apply(v);
      };
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          send();
        }
      });
      const row = el("div", "setup-entry");
      row.append(input, button("Set", send, "secondary"));
      return row;
    }

    function editor(card) {
      const box = el("div", "setup-editor");
      const food = card.fields.food ? card.fields.food.value : null;
      const foodKey = food === "AC" || food === "PC" ? food : "none";
      box.append(el("div", "setup-edit-label", "Food"));
      const foodChips = el("div", "setup-chips");
      for (const [id, label] of FOOD_CHIPS) foodChips.append(chip(label, foodKey === id, () => setField(card, { food: id })));
      box.append(foodChips);

      box.append(el("div", "setup-edit-label", "When (tap one or more)"));
      const timingChips = el("div", "setup-chips");
      for (const [meal, label] of MEAL_CHIPS) {
        timingChips.append(
          chip(label, state.timing.includes(meal), () => {
            state.timing = state.timing.includes(meal) ? state.timing.filter((m) => m !== meal) : [...state.timing, meal];
            draw();
          }),
        );
      }
      box.append(timingChips);
      box.append(button("Set these times", () => setField(card, { slots: MEAL_CHIPS.map(([m]) => m).filter((m) => state.timing.includes(m)).join(",") }), "secondary"));

      box.append(el("div", "setup-edit-label", "Strength"));
      const strengths = card.strength_options || [];
      if (strengths.length) {
        const row = el("div", "setup-chips");
        const current = card.fields.strength ? String(card.fields.strength.value) : "";
        for (const s of strengths) row.append(chip(s, current === s || current + " mg" === s, () => setField(card, { strength: s })));
        box.append(row);
      }
      box.append(typedRow("Strength in mg", "strength", "Type it, for example 500", (v) => setField(card, { strength: v })));

      box.append(el("div", "setup-edit-label", "Days"));
      const days = el("div", "setup-chips");
      const dur = card.fields.duration_days ? String(card.fields.duration_days.value) : "";
      for (const [id, label] of DAY_CHIPS) days.append(chip(label, dur === id, () => setField(card, { duration: id })));
      box.append(days);
      box.append(typedRow("Number of days", "days", "Type a number of days", (v) => setField(card, { duration: v })));
      box.append(button("Done editing", () => {
        state.editing = null;
        draw();
      }, "secondary"));
      return box;
    }

    function beginEdit(card) {
      state.editing = state.editing === card.id ? null : card.id;
      state.timing = (card.slots || []).map((s) => s.meal);
      draw();
    }

    function unscheduledBlock(card, box) {
      box.append(el("div", "setup-notsched", NOT_SCHEDULED));
      const kept = card.status === "confirmed";
      if (card.unsupported_reason && !kept) {
        const row = el("div", "setup-actions");
        row.append(button("Keep without reminder", () => act(card, "keep")), button("Remove", () => act(card, "remove"), "secondary setup-danger"));
        box.append(row);
      } else if (kept) {
        box.append(el("div", "setup-note", "Kept on the list without a reminder."));
        const row = el("div", "setup-actions");
        row.append(button("Undo", () => act(card, "reopen"), "secondary"), button("Remove", () => act(card, "remove"), "secondary setup-danger"));
        box.append(row);
      }
    }

    function medicineCard(card) {
      const box = el("section", "cg-card setup-card setup-review" + (card.open ? " check" : ""));
      const head = el("div", "setup-review-head");
      head.append(el("div", "setup-med-name", nameOf(card)));
      const flag = card.open ? ["Check this", "check"] : card.unsupported_reason || card.is_sos ? [card.status === "confirmed" || card.is_sos ? "No reminder" : "Check this", "muted"] : ["Clear", "clear"];
      head.append(el("span", "setup-flag " + flag[1], flag[0]));
      box.append(head);

      if (scheduled(card)) {
        box.append(el("div", "setup-med-when", doseWords(card)));
        box.append(el("div", "setup-med-when", [foodWords(card.fields.food && card.fields.food.value), daysWords(card)].filter(Boolean).join(" · ")));
        const printed = printedLines(card);
        for (const p of printed) {
          const line = el("div", "setup-printed" + (p.doubt ? " doubt" : ""));
          line.append(el("span", "setup-printed-field", FIELD_LABEL[p.name] || p.name), el("span", null, ` Printed: ${p.text}`));
          box.append(line);
        }
        if (card.open) {
          const row = el("div", "setup-actions");
          const doubts = printed.filter((p) => p.doubt);
          if (doubts.length && doubts.every((p) => p.acceptable)) row.append(button("Yes, that's right", () => act(card, "accept")));
          row.append(button("Change", () => beginEdit(card), "secondary"));
          box.append(row);
          if (doubts.some((p) => !p.acceptable)) box.append(el("div", "setup-note", "Nadi could not read this part. Tap Change and choose it."));
        }
      } else {
        box.append(el("div", "setup-med-when", doseWords(card)));
        unscheduledBlock(card, box);
      }

      if (card.note) box.append(el("div", "setup-note", card.note));
      const tools = el("div", "setup-actions setup-tools");
      if (scheduled(card) || (card.unsupported_reason && !card.locked)) tools.append(button(state.editing === card.id ? "Hide edit" : "Edit", () => beginEdit(card), "secondary setup-small"));
      tools.append(button("Read it to me", () => readIt(card), "secondary setup-small"));
      if (scheduled(card) || card.is_sos) tools.append(button("Remove", () => act(card, "remove"), "secondary setup-small setup-danger"));
      box.append(tools);
      const read = el("div", "setup-captions", null, { "aria-live": "polite", "data-read": card.id });
      if (state.notes[card.id]) read.append(el("p", "setup-note", state.notes[card.id]));
      box.append(read);
      if (state.editing === card.id) box.append(editor(card));
      return box;
    }

    function photoBlock() {
      const t = turn();
      const url = t.view && t.view.photo_url;
      const box = el("section", "cg-card setup-card setup-photo-row");
      if (!url || state.photoBroken) {
        box.append(el("div", "setup-note", "Photo not shown. Check each medicine against the printed prescription."));
        return box;
      }
      const thumb = el("button", "setup-thumb", null, { type: "button", "aria-label": "Enlarge the prescription photo" });
      const img = el("img", "setup-thumb-img", null, { src: url, alt: "Her prescription" });
      img.addEventListener("error", () => {
        state.photoBroken = true;
        draw();
      });
      thumb.append(img);
      thumb.addEventListener("click", () => {
        state.enlarged = true;
        draw();
      });
      box.append(thumb, el("div", "setup-note", "Tap the photo to enlarge it and compare. It is deleted once you save."));
      return box;
    }

    function lightbox(url) {
      const wrap = el("div", "setup-lightbox", null, { role: "dialog", "aria-label": "Prescription photo" });
      wrap.append(el("img", "setup-lightbox-img", null, { src: url, alt: "Her prescription, enlarged" }));
      wrap.append(button("Close", () => {
        state.enlarged = false;
        draw();
      }));
      return wrap;
    }

    function footer() {
      const list = cards();
      const need = list.filter((c) => c.open).length;
      const callsFor = list.filter((c) => scheduled(c) && !c.open).length;
      const box = el("section", "cg-card setup-card");
      box.append(el("div", "setup-summary", `${list.length} ${list.length === 1 ? "medicine" : "medicines"} · ${need} need a check`));
      box.append(
        el(
          "p",
          "setup-note",
          callsFor ? "Nadi will call at the times from step 1 for the medicines marked Clear." : "Nadi will not call for any of these yet.",
        ),
      );
      const save = el("button", "setup-primary", "Save the schedule", { type: "button" });
      const reason = !list.length ? "There are no medicines to save." : need ? `Check the ${need} ${need === 1 ? "medicine" : "medicines"} marked Check this first.` : "";
      save.disabled = Boolean(reason) || state.busy;
      save.addEventListener("click", saveSchedule);
      box.append(save);
      if (reason) box.append(el("p", "setup-note setup-reason", reason));
      return box;
    }

    // ---- stock (as before) ----

    function stockCard() {
      const box = el("section", "cg-card setup-card");
      box.append(el("h2", "setup-h2", "How many tablets does she have?"));
      box.append(el("p", "setup-note", "So Nadi knows when to suggest a refill. You can leave any of these empty."));
      if (state.stock === null) {
        box.append(el("p", "setup-note", "Loading..."));
        return box;
      }
      if (state.stockError) box.append(el("p", "setup-form-error", state.stockError));
      for (const row of state.stock) {
        const id = "setup-stock-" + row.id;
        const line = el("div", "setup-stock-row");
        line.append(el("label", "setup-stock-name", [bareName(row.name), row.strength].filter(Boolean).join(" "), { for: id }));
        const input = el("input", "setup-input setup-stock-input", null, { id, type: "number", min: "0", step: "1", inputmode: "numeric", placeholder: "0" });
        input.value = row.value;
        input.addEventListener("input", () => {
          row.value = input.value;
        });
        line.append(input);
        box.append(line);
      }
      return box;
    }

    function nextRow() {
      const row = el("div", "setup-stack");
      const next = el("button", "setup-primary", "Next: family rules", { type: "button" });
      next.addEventListener("click", async () => {
        if (!state.saved) return;
        if (await saveStock()) ctx.goNext();
      });
      const back = el("button", "setup-link", "Back", { type: "button" });
      back.addEventListener("click", () => ctx.goBack());
      row.append(next, back);
      return row;
    }

    function draw() {
      const t = turn();
      if (!t || !t.view || !Array.isArray(t.view.medicines)) {
        const card = el("section", "cg-card setup-card");
        card.append(
          el("h2", "setup-h2", "Add the prescription first"),
          el("p", "setup-note", "Step 2 reads the prescription. Then you check each medicine here."),
          button("Back to step 2", () => ctx.goBack()),
        );
        body.replaceChildren(card);
        return;
      }
      state.saved = state.saved || t.status === "done";
      const parts = [];
      if (state.saved) {
        parts.push(el("div", "setup-warnbox ok", "The schedule is saved."), stockCard(), nextRow());
      } else {
        parts.push(photoBlock(), ...cards().map(medicineCard), footer());
        if (state.enlarged && t.view.photo_url) parts.push(lightbox(t.view.photo_url));
      }
      body.replaceChildren(...parts);
      if (state.busy) for (const b of body.querySelectorAll("button, input")) b.disabled = true;
    }

    // ---- start ----

    if (turn() && turn().prescription_id) {
      refresh().then(() => {
        const t = turn();
        if (t && t.status === "done") loadStock();
      });
    } else {
      draw();
    }
  },

  validate() {
    const t = NS.rx.turn;
    if (t && t.status === "done") return true;
    if (active) active.errorLine.textContent = "Check every medicine and save the schedule first.";
    return false;
  },
};
