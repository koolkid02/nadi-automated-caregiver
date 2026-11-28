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

function medicineCard(medicine) {
  const classes = ["card", "rx-card"];
  if (medicine.highlight) classes.push("card--current");
  if (medicine.status === "confirmed") classes.push("card--confirmed");
  if (medicine.status === "removed") classes.push("card--removed");
  const card = el("section", classes.join(" "));
  card.dataset.medicineId = medicine.id;

  const header = el("div", "row");
  header.append(el("h3", "", medicine.title));
  const word = medicine.highlight && medicine.status === "pending" ? "Reading now" : STATUS_WORDS[medicine.status];
  header.append(el("span", "chip", word || ""));
  card.append(header);

  card.append(el("p", "hint", medicine.origin_label));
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
  const summary = el("div", "rx-summary");
  const notice = el("p", "notice");
  notice.hidden = true;
  const actions = el("div", "row");
  const again = el("button", "btn btn--ghost", "Hear again");
  again.type = "button";
  actions.append(again);
  talk.append(caption, notice, choices, summary, actions);

  const layout = el("div", "sample-layout");
  const photoColumn = el("div", "sample-photo");
  const cardsColumn = el("div", "sample-cards stack");
  layout.append(photoColumn, cardsColumn);
  host.append(provenance, talk, layout);

  function showNotice(text) {
    notice.textContent = text || "";
    notice.hidden = !text;
  }

  function setBusy(busy) {
    for (const button of talk.querySelectorAll("button")) button.disabled = busy;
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
      cardsColumn.textContent = "";
      again.hidden = true;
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
    if (next.awaiting.kind === "summary") {
      summary.append(button("Confirm schedule", "btn--primary", confirmSchedule));
    } else {
      for (const option of next.awaiting.options) {
        const primary = option.id === "correct" ? "btn--primary" : "";
        choices.append(button(option.label, primary, () => answer(option.id)));
      }
    }
    again.hidden = false;

    cardsColumn.textContent = "";
    let currentCard = null;
    for (const medicine of view.medicines) {
      const card = medicineCard(medicine);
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
