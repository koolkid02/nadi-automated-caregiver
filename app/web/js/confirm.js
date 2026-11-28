// The confirmation screen: Nadi reads each medicine back, the caregiver answers by tap.
// Split view (photo beside the full list), the card being read is highlighted and its doubtful
// fields are marked with a word, every closed choice is a row of buttons, and the summary ends
// with "Confirm schedule". Every string from the server (brand names read from a photo included)
// is untrusted: DOM is built with createElement/textContent only (no HTML strings).
import { speak, stopSpeaking } from "./voice_io.js";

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
  if (source === "match") return el("span", "conf conf--none", "from Nadi's medicine list");
  return confidence(field.level);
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

function medicineCard(medicine, onReopen) {
  const classes = ["card", "rx-card"];
  if (medicine.highlight) classes.push("card--current");
  if (medicine.status === "confirmed") classes.push("card--confirmed");
  if (medicine.status === "removed") classes.push("card--removed");
  const card = el("section", classes.join(" "));
  card.dataset.medicineId = medicine.id;
  if (onReopen && !medicine.highlight && medicine.status !== "removed") {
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

  card.append(el("p", "hint", medicine.origin_label));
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
  return card;
}

export function mountConfirm(host, firstTurn, options = {}) {
  host.textContent = "";
  let turn = firstTurn;
  let photoUrl = null;
  let photoDone = false;

  const provenance = el("p", "rx-provenance");
  const talk = el("section", "card rx-talk");
  const caption = el("div", "rx-line");
  caption.setAttribute("aria-live", "polite");
  const choices = el("div", "rx-options");
  choices.setAttribute("role", "group");
  choices.setAttribute("aria-label", "Your answer");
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
  talk.append(caption, notice, choices, summaryBody, summary, actions);

  const layout = el("div", "sample-layout");
  const photoColumn = el("div", "sample-photo");
  const cardsColumn = el("div", "sample-cards stack");
  layout.append(photoColumn, cardsColumn);
  host.append(provenance, talk, layout);

  function showNotice(text) {
    notice.textContent = text || "";
    notice.hidden = !text;
  }

  let busy = false; // one request at a time: a double tap on a button or a card is ignored

  function setBusy(value) {
    busy = value;
    for (const button of talk.querySelectorAll("button")) button.disabled = value;
  }

  function button(label, className, onClick) {
    const b = el("button", "btn " + className, label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  async function post(path, body) {
    setBusy(true);
    try {
      const res = await fetch(path, {
        method: "POST",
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
      stopSpeaking();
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
    again.hidden = false;
    startOver.hidden = done; // a saved schedule is not started over from here

    cardsColumn.textContent = "";
    let currentCard = null;
    for (const medicine of view.medicines) {
      const card = medicineCard(medicine, done ? null : reopenCard);
      if (medicine.highlight) currentCard = card;
      cardsColumn.append(card);
    }
    if (currentCard && currentCard.scrollIntoView) currentCard.scrollIntoView({ block: "nearest" });

    if (speakIt) {
      speak(next.say, caption);
    } else {
      stopSpeaking();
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

  startOver.addEventListener("click", abandon);
  again.addEventListener("click", () => {
    if (turn && turn.say) speak(turn.say, caption);
  });

  render(firstTurn, options.speak !== false);
  return {
    stop() {
      stopSpeaking();
    },
  };
}
