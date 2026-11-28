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

function medicineText(med) {
  return med.name + " (" + med.count_label + ")";
}

function groupLine(group) {
  const line = node("li", "upcoming__dose");
  line.append(node("span", "upcoming__time", group.time_label + " · " + group.phase_label + ": "));
  line.append(node("span", "", group.medicines.map(medicineText).join(", ")));
  return line;
}

function plainList(title, entries) {
  const box = node("div", "upcoming__list");
  box.append(node("h4", "", title));
  const list = node("ul", "upcoming__lines");
  for (const entry of entries) {
    list.append(node("li", "", entry.name + " — " + entry.line));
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
  let day = null;
  let list = null;
  for (const group of data.groups) {
    if (group.day_label !== day) {
      day = group.day_label;
      el.append(node("h4", "upcoming__day", day));
      list = node("ul", "upcoming__lines");
      el.append(list);
    }
    list.append(groupLine(group));
  }
  if (!data.groups.length && data.empty_reason) el.append(node("p", "muted", data.empty_reason));
  if (data.sos.length) el.append(plainList("When needed (no reminder)", data.sos));
  if (data.not_scheduled.length) el.append(plainList("Not scheduled", data.not_scheduled));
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
