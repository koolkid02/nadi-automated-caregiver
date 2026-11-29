// The confirmation screen: Nadi reads each medicine back, the caregiver answers by tap.
// Split view (photo beside the full list), the card being read is highlighted and its doubtful
// fields are marked with a word, every closed choice is a row of buttons, and the summary ends
// with "Confirm schedule". Every string from the server (brand names read from a photo included)
// is untrusted: DOM is built with createElement/textContent only (no HTML strings).
import { canRecord } from "./recorder.js";
import { holdToTalk, speak, stopSpeaking } from "./voice_io.js";

const FIELD_LABELS = {
  brand: "Brand",
  strength: "Strength",
  form: "Form",
  dose_count: "Dose count",
  pattern: "Pattern",
  food: "Food",
  duration_days: "Duration (days)",
};

const LEVEL_WORDS = { high: "high", medium: "medium", low: "low", none: "confidence not given" };
const STATUS_WORDS = { confirmed: "Confirmed", removed: "Removed", pending: "Not confirmed yet" };
const STALE = "This screen was out of date, so it was refreshed. Please answer again.";
const MAX_VOICE_MS = 15000;
// The two languages of the read-back; the labels are in their own language so each can be found by its reader.
const LANGUAGES = [["en", "English"], ["hi", "हिन्दी"]];
const VOICE_HINT_INSECURE = "Voice needs localhost or HTTPS \u2014 tap a reply instead";
const VOICE_HINT_UNSUPPORTED = "This browser cannot record voice \u2014 tap a reply instead";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function confidence(level) {
  const known = Object.prototype.hasOwnProperty.call(LEVEL_WORDS, level) ? level : "none";
  return el("span", "conf conf--" + known, LEVEL_WORDS[known]);
}

// Where a value came from: a word the caregiver can trust, never invented confidence.
function provenanceWord(field) {
  const source = String(field.source || "");
  if (source.startsWith("caregiver")) return el("span", "conf conf--high", "set by you");
  if (source === "typed") return el("span", "conf conf--none", "typed by you, still to check");
  if (source === "match") return el("span", "conf conf--none", "from Nadi's medicine list");
  return confidence(field.level);
}

// The typed-correction form (D-15): only the fields that changed are sent, and the server checks every one.
const EDIT_INPUTS = [
  ["brand", "Medicine name", "brand"],
  ["strength", "Strength", "strength"],
  ["dose_count", "Dose count (0.5, 1, 2 ...)", "dose_count"],
  ["pattern", "Timing (for example 1-0-1 or OD)", "pattern"],
  ["duration", "Duration (days, or ongoing)", "duration_days"],
];
const EDIT_SELECTS = [
  ["form", "Form", "form", [["", "Choose"], ["tablet", "Tablet"], ["capsule", "Capsule"], ["syrup", "Syrup"], ["drops", "Drops"], ["injection", "Injection"], ["other", "Other (not scheduled)"]]],
  ["food", "Food", "food", [["", "Choose"], ["AC", "Before food (AC)"], ["PC", "After food (PC)"], ["none", "No food instruction"]]],
];

function initialValue(medicine, fieldName) {
  const field = medicine.fields[fieldName];
  const value = field ? field.value : null;
  return value === null || value === undefined ? "" : String(value).trim();
}

export function editor(medicine, onSave, onCancel) {
  const form = el("form", "rx-edit");
  form.noValidate = true;
  const inputs = {};
  const errorNodes = {};
  const initial = {};

  function addField(name, labelText, control) {
    const wrap = el("div", "field");
    const id = "edit-" + medicine.id + "-" + name;
    control.id = id;
    const label = el("label", "", labelText);
    label.htmlFor = id;
    const error = el("div", "field-error");
    error.setAttribute("role", "alert");
    inputs[name] = control;
    errorNodes[name] = error;
    wrap.append(label, control, error);
    form.append(wrap);
  }

  for (const [name, labelText, fieldName] of EDIT_INPUTS) {
    const input = el("input");
    input.type = "text";
    input.maxLength = name === "brand" ? 80 : 40;
    initial[name] = initialValue(medicine, fieldName);
    input.value = initial[name];
    addField(name, labelText, input);
  }
  for (const [name, labelText, fieldName, choices] of EDIT_SELECTS) {
    const select = el("select");
    for (const [value, text] of choices) {
      const option = el("option", "", text);
      option.value = value;
      select.append(option);
    }
    const current = initialValue(medicine, fieldName);
    initial[name] = choices.some(([value]) => value === current) ? current : "";
    select.value = initial[name];
    addField(name, labelText, select);
  }

  const general = el("p", "notice");
  general.hidden = true;
  const actions = el("div", "row");
  const save = el("button", "btn btn--primary", "Save change");
  save.type = "submit";
  const cancel = el("button", "btn btn--ghost", "Cancel");
  cancel.type = "button";
  cancel.addEventListener("click", onCancel);
  actions.append(save, cancel);
  form.append(general, actions);

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const fields = {};
    for (const [name, control] of Object.entries(inputs)) {
      const value = control.value.trim();
      if (value !== initial[name]) fields[name] = value;
    }
    showErrors({});
    onSave(fields, showErrors);
  });

  function showErrors(errors) {
    general.hidden = true;
    for (const [name, node] of Object.entries(errorNodes)) node.textContent = errors[name] || "";
    const stray = Object.entries(errors).filter(([name]) => !errorNodes[name]);
    if (stray.length) {
      general.textContent = stray.map(([, message]) => message).join(" ");
      general.hidden = false;
    }
  }

  return form;
}

function problem(data, fallback) {
  return data && typeof data.detail === "string" ? data.detail : fallback;
}

function photoNode(view, done, zoom) {
  if (done) return el("p", "muted", "The photo was deleted when you confirmed the schedule.");
  if (!view.photo_url) return el("p", "muted", "Photo not added yet");
  const img = el("img", "rx-photo");
  img.src = view.photo_url;
  img.alt = "The prescription photo";
  if (!zoom) return img;
  const wrap = el("div");
  const opener = el("button", "thumb-btn");
  opener.type = "button";
  opener.setAttribute("aria-label", "Zoom the prescription photo");
  opener.append(img);
  opener.addEventListener("click", () => zoom(view.photo_url, opener));
  wrap.append(opener, el("p", "hint", "Tap the photo to zoom"));
  return wrap;
}

// The summary before Confirm schedule: dose times per meal slot, then one line block per medicine.
// Every card that has a provenance label shows it (the hand-written fixture label, D-16).
function summaryCard(medicine) {
  const card = el("section", "card rx-summary-card");
  card.dataset.medicineId = medicine.id;
  const header = el("div", "row");
  header.append(el("h3", "", medicine.name));
  if (medicine.provenance_label) header.append(el("span", "chip rx-label", medicine.provenance_label));
  card.append(header);
  if (medicine.ingredients_line) card.append(el("p", "hint", "Contains: " + medicine.ingredients_line));
  if (medicine.times_line) card.append(el("p", "", medicine.times_line));
  if (medicine.dates_line) card.append(el("p", "", medicine.dates_line));
  if (medicine.note) card.append(el("p", "hint", medicine.note));
  return card;
}

function summaryNode(summary) {
  const wrap = el("div", "stack");
  if (summary.groups && summary.groups.length) {
    const times = el("section", "card");
    times.append(el("h3", "", "Dose times (India time)"));
    for (const group of summary.groups) {
      const row = el("p", "rx-dose-group");
      const parts = group.entries.map((entry) => entry.time + " " + entry.phase_label + ": " + entry.names.join(", "));
      row.append(el("strong", "", group.meal_label + " \u00b7 "), document.createTextNode(parts.join(" \u00b7 ")));
      times.append(row);
    }
    wrap.append(times);
  }
  // The two notes Nadi also says aloud (once): what "when needed" means, and the duplicate-ingredient caution.
  if (summary.sos_note) wrap.append(el("p", "notice rx-sos-note", summary.sos_note));
  for (const caution of summary.dup_cautions || []) wrap.append(el("p", "notice rx-caution", caution.text));
  const scheduled = summary.medicines.filter((medicine) => medicine.kind !== "unsupported");
  const notScheduled = summary.medicines.filter((medicine) => medicine.kind === "unsupported");
  for (const medicine of scheduled) wrap.append(summaryCard(medicine));
  if (notScheduled.length) {
    wrap.append(el("h3", "", "Not scheduled"));
    wrap.append(el("p", "hint", "Nadi cannot make a schedule for these. Please ask your doctor or pharmacist."));
    for (const medicine of notScheduled) wrap.append(summaryCard(medicine));
  }
  return wrap;
}

function medicineCard(medicine, onReopen, tools) {
  const classes = ["card", "rx-card"];
  if (medicine.highlight) classes.push("card--current");
  if (medicine.status === "confirmed") classes.push("card--confirmed");
  if (medicine.status === "removed") classes.push("card--removed");
  const card = el("section", classes.join(" "));
  card.dataset.medicineId = medicine.id;
  const editing = Boolean(tools) && tools.editingId === medicine.id;
  if (onReopen && !medicine.highlight && medicine.status !== "removed" && !editing) {
    // Tap any other card to go back to it (D-03); the keyboard works too.
    card.classList.add("rx-card--tappable");
    card.tabIndex = 0;
    card.setAttribute("role", "button");
    card.setAttribute("aria-label", "Read " + medicine.title + " again");
    card.addEventListener("click", () => onReopen(medicine.id));
    card.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        onReopen(medicine.id);
      }
    });
  }

  const header = el("div", "row");
  header.append(el("h3", "", medicine.title));
  const word = medicine.highlight && medicine.status === "pending" ? "Reading now" : STATUS_WORDS[medicine.status];
  header.append(el("span", "chip", word || ""));
  card.append(header);

  card.append(el("p", "hint", medicine.added_label || medicine.origin_label));
  if (onReopen && !medicine.highlight && medicine.status === "confirmed") {
    card.append(el("p", "hint", "Tap to change this one"));
  }
  if (medicine.ingredients_line) {
    const text = medicine.ingredients && medicine.ingredients.length
      ? "Contains: " + medicine.ingredients_line
      : medicine.ingredients_line;
    card.append(el("p", medicine.ingredients && medicine.ingredients.length ? "hint" : "notice", text));
  }
  if (medicine.note) card.append(el("p", "hint", medicine.note));
  if (medicine.unsupported_reason) card.append(el("p", "notice", "Nadi will not schedule this one."));

  const list = el("dl", "kv");
  for (const [name, label] of Object.entries(FIELD_LABELS)) {
    const field = medicine.fields[name];
    if (!field) continue;
    const row = el("dd", field.doubtful ? "field--doubt" : "");
    row.append(el("span", "", field.display + " "), provenanceWord(field));
    if (field.doubtful) row.append(el("span", "tag tag--check", " check"));
    list.append(el("dt", "", label), row);
  }
  card.append(list);

  if (tools && medicine.status !== "removed") {
    const stop = (handler) => (event) => {
      event.stopPropagation(); // the card itself reopens on tap; its own buttons must not
      handler();
    };
    if (editing) {
      card.append(editor(medicine, (fields, showErrors) => tools.onSave(medicine.id, fields, showErrors), tools.onCancel));
    } else {
      const bar = el("div", "row");
      const edit = el("button", "btn btn--ghost", "Edit");
      edit.type = "button";
      edit.addEventListener("click", stop(() => tools.onEdit(medicine.id)));
      const remove = el("button", "btn btn--ghost", "Remove");
      remove.type = "button";
      let armed = false;
      remove.addEventListener(
        "click",
        stop(() => {
          if (!armed) {
            armed = true; // a second tap confirms: a removed card cannot be brought back except by adding it again
            remove.textContent = "Really remove?";
            return;
          }
          tools.onRemove(medicine.id);
        }),
      );
      // WR-01: a medicine Nadi will not schedule can only be kept without reminders or removed, never edited into a daily one.
      if (!medicine.locked) bar.append(edit);
      bar.append(remove);
      card.append(bar);
    }
  }
  return card;
}

export function mountConfirm(host, firstTurn, options = {}) {
  host.textContent = "";
  let turn = firstTurn;
  let photoUrl = null;
  let photoDone = false;

  const provenance = el("p", "rx-provenance");
  const talk = el("section", "card rx-talk");
  // CONF-01: the read-back can follow the caregiver's language for this prescription (the screen itself stays English).
  const langRow = el("div", "row rx-lang");
  langRow.setAttribute("role", "group");
  langRow.setAttribute("aria-label", "Language Nadi speaks");
  const langButtons = {};
  for (const [code, label] of LANGUAGES) {
    const b = el("button", "btn btn--ghost", label);
    b.type = "button";
    b.lang = code;
    langButtons[code] = b;
    langRow.append(b);
  }
  const caption = el("div", "rx-line");
  caption.setAttribute("aria-live", "polite");
  const choices = el("div", "rx-options");
  choices.setAttribute("role", "group");
  choices.setAttribute("aria-label", "Your answer");
  // CONF-06: the caregiver can type the answer in their own words (English, Hindi or Hinglish); the server
  // understands it, and anything it cannot is a "Sorry, I didn't catch that" with the buttons still here.
  const typed = el("form", "row rx-type");
  typed.noValidate = true;
  const typedLabel = el("label", "hint", "Type your answer");
  typedLabel.htmlFor = "rx-type-input";
  const typedInput = el("input");
  typedInput.id = "rx-type-input";
  typedInput.type = "text";
  typedInput.maxLength = 200;
  typedInput.autocomplete = "off";
  typedInput.setAttribute("aria-label", "Type your answer");
  const typedSend = el("button", "btn", "Send");
  typedSend.type = "submit";
  typed.append(typedLabel, typedInput, typedSend);
  // VOICE-02: hold the mic (up to 15 s) and speak; the server transcribes and understands it like a typed answer.
  // Without a secure origin the mic is replaced by a plain hint, and the buttons and the typed box still work.
  const voice = el("div", "rx-voice");
  const voiceRow = el("div", "row");
  const heardLine = el("p", "rx-heard");
  heardLine.hidden = true;
  const voiceNote = el("div", "rx-voice-note");
  voiceNote.setAttribute("aria-live", "polite");
  let mic = null;
  let countdown = null;
  if (canRecord()) {
    mic = el("button", "mic-btn", "Hold to talk");
    mic.type = "button";
    mic.setAttribute("aria-label", "Hold to talk, up to 15 seconds");
    countdown = el("span", "countdown");
    countdown.setAttribute("aria-live", "off");
    voiceRow.append(mic, countdown);
  } else {
    voiceRow.append(el("p", "hint", window.isSecureContext ? VOICE_HINT_UNSUPPORTED : VOICE_HINT_INSECURE));
  }
  voice.append(voiceRow, heardLine, voiceNote);
  const summaryBody = el("div", "rx-summary-body");
  const summary = el("div", "rx-summary");
  const notice = el("p", "notice");
  notice.hidden = true;
  const actions = el("div", "row");
  const again = el("button", "btn btn--ghost", "Hear again");
  again.type = "button";
  const startOver = el("button", "btn btn--ghost", "Start over");
  startOver.type = "button";
  actions.append(again, startOver);
  talk.append(langRow, caption, notice, choices, typed, voice, summaryBody, summary, actions);

  const layout = el("div", "sample-layout");
  const photoColumn = el("div", "sample-photo");
  const cardsColumn = el("div", "sample-cards stack");
  layout.append(photoColumn, cardsColumn);
  host.append(provenance, talk, layout);

  function showNotice(text) {
    notice.textContent = text || "";
    notice.hidden = !text;
  }

  let editingId = null;
  let busy = false; // one request at a time: a double tap on a button or a card is ignored

  // Half-duplex: the mic is off while a request runs and while Nadi is speaking, so she never hears herself.
  let speaking = false;
  let speakToken = 0;

  function syncMic() {
    if (mic) mic.disabled = busy || speaking;
  }

  function setBusy(value) {
    busy = value;
    for (const button of talk.querySelectorAll("button")) button.disabled = value;
    syncMic();
  }

  function talkSpeak(says, into) {
    const mine = ++speakToken;
    speaking = true;
    syncMic();
    speak(says, into)
      .catch((err) => console.error(err))
      .finally(() => {
        if (mine !== speakToken) return; // a newer line took over
        speaking = false;
        syncMic();
      });
  }

  function quiet() {
    speakToken += 1;
    speaking = false;
    stopSpeaking();
    syncMic();
  }

  function button(label, className, onClick) {
    const b = el("button", "btn " + className, label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  async function post(path, body, extra = {}) {
    setBusy(true);
    try {
      const res = await fetch(path, {
        method: extra.method || "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => null);
      if (res.ok) {
        showNotice("");
        render(data, true);
        return;
      }
      if (res.status === 409) {
        await reload(problem(data, STALE));
        return;
      }
      if (res.status === 422 && data && data.errors && extra.onInvalid) {
        extra.onInvalid(data.errors);
        return;
      }
      showNotice(problem(data, "Could not save that (error " + res.status + ")."));
    } catch (err) {
      showNotice("Could not reach the server.");
      console.error(err);
    } finally {
      setBusy(false);
    }
  }

  async function reload(message) {
    try {
      const res = await fetch("/api/rx/" + encodeURIComponent(turn.prescription_id));
      const data = await res.json();
      if (res.ok) render(data, false);
      showNotice(message || "");
    } catch (err) {
      showNotice("Could not reach the server.");
      console.error(err);
    }
  }

  function answer(optionId) {
    const awaiting = turn.awaiting;
    return post("/api/rx/" + encodeURIComponent(turn.prescription_id) + "/answer", {
      type: "choice",
      value: optionId,
      medicine_id: awaiting.medicine_id,
      expected_version: turn.version,
    });
  }

  function sendText(text) {
    const awaiting = turn.awaiting;
    return post("/api/rx/" + encodeURIComponent(turn.prescription_id) + "/answer", {
      type: "text",
      value: text,
      medicine_id: awaiting.medicine_id,
      expected_version: turn.version,
    });
  }

  // The recording goes to the server in memory only; what Saaras heard comes back once, shown, never saved.
  async function sendVoice(recorded) {
    const form = new FormData();
    form.append("audio", recorded.blob, "rec." + recorded.ext);
    form.append("expected_version", String(turn.version));
    setBusy(true);
    try {
      const res = await fetch("/api/rx/" + encodeURIComponent(turn.prescription_id) + "/answer-voice", {
        method: "POST",
        body: form,
      });
      const data = await res.json().catch(() => null);
      if (res.status === 409) {
        await reload(problem(data, STALE));
        return;
      }
      if (!res.ok) {
        showNotice(problem(data, "Could not send the voice answer (error " + res.status + ")."));
        return;
      }
      showNotice("");
      if (data.voice === "ok") {
        render(data, true);
        heardLine.textContent = "You said: " + data.heard;
        heardLine.hidden = false;
        return;
      }
      // Voice was not available or not heard: nothing changed, the question is still on the screen.
      heardLine.hidden = true;
      speakVoiceNote(data.say);
    } catch (err) {
      showNotice("Could not reach the server.");
      console.error(err);
    } finally {
      setBusy(false);
    }
  }

  function speakVoiceNote(says) {
    quiet();
    talkSpeak(says, voiceNote);
  }

  // Switch Nadi's lines for this prescription; the server re-asks the current question in the new language.
  function setLanguage(code) {
    if (busy || !turn || !turn.awaiting || turn.status === "done") return Promise.resolve();
    return post("/api/rx/" + encodeURIComponent(turn.prescription_id) + "/language", {
      lang: code,
      expected_version: turn.version,
    });
  }

  function confirmSchedule() {
    return post("/api/rx/" + encodeURIComponent(turn.prescription_id) + "/confirm", {
      expected_version: turn.version,
    });
  }

  function reopenCard(medicineId) {
    if (busy || !turn || turn.status === "done") return Promise.resolve();
    return post(
      "/api/rx/" + encodeURIComponent(turn.prescription_id) + "/medicines/" + encodeURIComponent(medicineId) + "/reopen",
      { expected_version: turn.version },
    );
  }

  const base = () => "/api/rx/" + encodeURIComponent(turn.prescription_id) + "/medicines";

  function saveEdit(medicineId, fields, showErrors) {
    if (busy) return Promise.resolve();
    return post(
      base() + "/" + encodeURIComponent(medicineId) + "/edit",
      { fields, expected_version: turn.version },
      { onInvalid: showErrors },
    );
  }

  function removeCard(medicineId) {
    if (busy) return Promise.resolve();
    return post(base() + "/" + encodeURIComponent(medicineId), { expected_version: turn.version }, { method: "DELETE" });
  }

  function addMedicine() {
    if (busy || !turn || turn.status === "done") return Promise.resolve();
    return post(base(), { expected_version: turn.version });
  }

  // Start over: the server abandons this prescription and deletes its photo copy.
  async function abandon() {
    setBusy(true);
    try {
      const res = await fetch("/api/rx/" + encodeURIComponent(turn.prescription_id) + "/abandon", { method: "POST" });
      if (!res.ok) {
        const data = await res.json().catch(() => null);
        showNotice(problem(data, "Could not start over (error " + res.status + ")."));
        return;
      }
      quiet();
      host.textContent = "";
      host.append(el("p", "notice", "Started over. The photo copy was deleted. Pick a sample to read again."));
    } catch (err) {
      showNotice("Could not reach the server.");
      console.error(err);
    } finally {
      setBusy(false);
    }
  }

  function renderPhoto(view, done) {
    const url = view.photo_url || null;
    if (url === photoUrl && done === photoDone && photoColumn.firstChild) return;
    photoUrl = url;
    photoDone = done;
    photoColumn.textContent = "";
    photoColumn.append(photoNode(view, done, options.zoom));
  }

  const tools = {
    editingId: null,
    onEdit(id) {
      if (busy) return;
      editingId = id;
      renderCards(false);
    },
    onCancel() {
      editingId = null;
      renderCards(false);
    },
    onSave: saveEdit,
    onRemove: removeCard,
  };

  function renderCards(done) {
    tools.editingId = editingId;
    cardsColumn.textContent = "";
    let currentCard = null;
    for (const medicine of turn.view.medicines) {
      if (medicine.status === "removed") continue; // a removed medicine leaves the list
      const card = medicineCard(medicine, done ? null : reopenCard, done ? null : tools);
      if (medicine.highlight || medicine.id === editingId) currentCard = card;
      cardsColumn.append(card);
    }
    if (!done) {
      const add = el("button", "btn btn--ghost", "Add medicine");
      add.type = "button";
      add.addEventListener("click", addMedicine);
      cardsColumn.append(add);
    }
    if (currentCard && currentCard.scrollIntoView) currentCard.scrollIntoView({ block: "nearest" });
  }

  function render(next, speakIt) {
    turn = next;
    if (!next || !next.awaiting) {
      // No session: a photo still being read, a failed read, or a prescription that was started over.
      caption.textContent = "";
      choices.textContent = "";
      summary.textContent = "";
      summaryBody.textContent = "";
      cardsColumn.textContent = "";
      again.hidden = true;
      startOver.hidden = true;
      langRow.hidden = true;
      showNotice("This prescription is no longer being confirmed. Pick a sample to start again.");
      return;
    }
    const view = next.view;
    const done = next.status === "done";
    provenance.textContent = view.provenance_line || "";
    provenance.hidden = !view.provenance_line;
    renderPhoto(view, done);

    choices.textContent = "";
    summary.textContent = "";
    summaryBody.textContent = "";
    typed.hidden = next.awaiting.kind === "summary" || next.awaiting.kind === "done" || next.awaiting.kind === "edit";
    voice.hidden = typed.hidden;
    heardLine.hidden = true;
    voiceNote.textContent = "";
    if (next.awaiting.kind === "summary") {
      if (view.summary) summaryBody.append(summaryNode(view.summary));
      summary.append(button("Confirm schedule", "btn--primary", confirmSchedule));
    } else {
      const patterns = [];
      for (const option of next.awaiting.options) {
        if (next.awaiting.reason === "unsupported" && option.id.startsWith("pattern:")) {
          patterns.push(option);
          continue;
        }
        const primary = option.id === "correct" ? "btn--primary" : "";
        choices.append(button(option.label, primary, () => answer(option.id)));
      }
      if (patterns.length) {
        // An unreadable pattern can be fixed by choosing the timing; nothing is picked for the caregiver.
        choices.append(el("p", "hint", "Or choose the timing:"));
        for (const option of patterns) choices.append(button(option.label, "btn--ghost", () => answer(option.id)));
      }
    }
    langRow.hidden = done; // a saved schedule is not read back again
    for (const [code, b] of Object.entries(langButtons)) {
      b.setAttribute("aria-pressed", String(code === next.lang));
      b.classList.toggle("btn--primary", code === next.lang);
      b.classList.toggle("btn--ghost", code !== next.lang);
    }
    again.hidden = false;
    startOver.hidden = done; // a saved schedule is not started over from here

    // A medicine the caregiver just added waits for its form: open it.
    editingId = next.awaiting.kind === "edit" ? next.awaiting.medicine_id : null;
    renderCards(done);

    if (speakIt) {
      quiet();
      talkSpeak(next.say, caption);
    } else {
      quiet();
      showCaptions(next.say);
    }
  }

  // Captions without sound: used when a screen is restored and nothing has been tapped yet.
  function showCaptions(says) {
    caption.textContent = "";
    for (const say of says) {
      const line = el("p", "caption", say.text);
      line.lang = say.lang;
      caption.append(line);
    }
  }

  typed.addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = typedInput.value.trim();
    if (!text || busy || !turn || !turn.awaiting) return;
    await sendText(text);
    typedInput.value = "";
    if (!typed.hidden) typedInput.focus();
  });

  for (const [code, b] of Object.entries(langButtons)) b.addEventListener("click", () => setLanguage(code));
  startOver.addEventListener("click", abandon);
  again.addEventListener("click", () => {
    if (turn && turn.say) talkSpeak(turn.say, caption);
  });

  if (mic) {
    holdToTalk(mic, {
      maxMs: MAX_VOICE_MS,
      onTick: (remaining) => {
        countdown.textContent = remaining === null ? "" : Math.ceil(remaining / 1000) + " s left";
      },
      onAudio: sendVoice,
      onError: (message) => showNotice(message),
    });
  }

  render(firstTurn, options.speak !== false);
  return {
    stop() {
      stopSpeaking();
    },
  };
}
