// The dashboard's Upcoming doses card: the next ring groups from the saved schedule, in IST.
// The server does all the time maths; this module only lays the lines out and re-reads the
// endpoint when the schedule or the app clock changes. DOM is built with createElement/textContent only.
import { onEvent } from "./sse.js";

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}

// The label goes next to a medicine only when the card's note does not already say it (D-16):
// with one source for everything the note at the top is enough; mixed sources are labelled one by one.
function labelFor(entry, notes) {
  const label = entry.provenance_label;
  if (!label || (notes.length === 1 && notes[0] === label)) return null;
  return label;
}

function medicineSpan(med, notes, text) {
  const span = node("span", "", text);
  const label = labelFor(med, notes);
  if (label) span.append(node("span", "upcoming__label", " [" + label + "]"));
  return span;
}

function groupLine(group, notes) {
  const line = node("li", "upcoming__dose");
  line.append(node("span", "upcoming__time", group.time_label + " · " + group.phase_label + ": "));
  group.medicines.forEach((med, index) => {
    if (index) line.append(document.createTextNode(", "));
    line.append(medicineSpan(med, notes, med.name + " (" + med.count_label + ")"));
  });
  return line;
}

function plainList(title, entries, notes) {
  const box = node("div", "upcoming__list");
  box.append(node("h4", "", title));
  const list = node("ul", "upcoming__lines");
  for (const entry of entries) {
    const item = node("li", "");
    item.append(medicineSpan(entry, notes, entry.name + " — " + entry.line));
    list.append(item);
  }
  box.append(list);
  return box;
}

function render(el, data) {
  el.textContent = "";
  if (data.empty_reason && !data.groups.length && !data.sos.length && !data.not_scheduled.length) {
    el.append(node("p", "muted", data.empty_reason));
    return;
  }
  const notes = data.provenance_notes || [];
  for (const note of notes) el.append(node("p", "provenance-note", note));
  let day = null;
  let list = null;
  for (const group of data.groups) {
    if (group.day_label !== day) {
      day = group.day_label;
      el.append(node("h4", "upcoming__day", day));
      list = node("ul", "upcoming__lines");
      el.append(list);
    }
    list.append(groupLine(group, notes));
  }
  if (!data.groups.length && data.empty_reason) el.append(node("p", "muted", data.empty_reason));
  if (data.sos.length) el.append(plainList("When needed (no reminder)", data.sos, notes));
  if (data.not_scheduled.length) el.append(plainList("Not scheduled", data.not_scheduled, notes));
}

export async function mountUpcoming(el) {
  el.classList.add("upcoming");
  async function load() {
    try {
      const res = await fetch("/api/schedule/upcoming");
      if (!res.ok) throw new Error("upcoming " + res.status);
      render(el, await res.json());
    } catch (err) {
      console.error(err);
      el.textContent = "";
      el.append(node("p", "notice", "Could not load the upcoming doses."));
    }
  }
  for (const type of ["schedule.changed", "clock.changed"]) {
    onEvent(type, () => {
      if (el.isConnected) load();
    });
  }
  await load();
}
