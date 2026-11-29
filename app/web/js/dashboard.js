// Caregiver dashboard: saved profile, caregiver, the two separate consents and the
// recent test calls (shown only with the caregiver-view consent, PROF-03).
// DOM is built with createElement/textContent only.
import { onEvent } from "./sse.js";
import { mountUpcoming } from "./upcoming.js";

const LANGUAGE_NAMES = { en: "English", hi: "Hindi" };
const MEALS = [
  ["breakfast", "Breakfast"],
  ["lunch", "Lunch"],
  ["dinner", "Dinner"],
  ["bedtime", "Bedtime"],
];

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}

// "+919876543210" -> "+91 •••••• 3210": only the last 4 digits are shown (T-01-08).
export function maskPhone(phone) {
  const digits = String(phone || "").replace(/\D/g, "");
  if (digits.length < 4) return "••••";
  const last4 = digits.slice(-4);
  const prefix = digits.length > 10 ? "+" + digits.slice(0, digits.length - 10) + " " : "";
  return prefix + "•••••• " + last4;
}

function formatIst(iso) {
  if (!iso) return "not recorded";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "not recorded";
  return (
    new Intl.DateTimeFormat("en-IN", {
      timeZone: "Asia/Kolkata",
      day: "numeric",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(d) + " IST"
  );
}

function kv(rows) {
  const dl = node("dl", "kv");
  for (const [k, v] of rows) {
    dl.append(node("dt", "", k));
    if (v instanceof Node) {
      const dd = node("dd");
      dd.append(v);
      dl.append(dd);
    } else {
      dl.append(node("dd", "", v));
    }
  }
  return dl;
}

function yesNo(value) {
  return node("span", value ? "yesno--yes" : "yesno--no", value ? "Yes" : "No");
}

function card(title, body) {
  const c = node("section", "card");
  c.append(node("h3", "", title), body);
  return c;
}

const CALLS_OFF_TEXT =
  "Caregiver view is off. Turn on 'Caregiver may see adherence' in the profile to see calls.";

function capitalize(text) {
  const t = String(text || "");
  return t.charAt(0).toUpperCase() + t.slice(1);
}

// Outcome wording is limited to what happened on the phone: what the patient said, and nothing more.
function outcomeText(call) {
  switch (call.outcome) {
    case "replied":
      return call.reply ? "Replied: " + call.reply : "Replied";
    case "no_answer":
      return "No answer";
    case "declined":
      return "Declined";
    case "abandoned":
      return "Ended without a reply";
    case "agreed":
      return "Setup agreed";
    case "refused":
      return "Said no on the setup call";
    case "not_now":
      return "Asked to be called later";
    case "taken":
      return "Said taken on the call";
    case "not_yet":
      return "Said not yet";
    case "not_eaten":
      return "Said not eaten yet";
    case "warning":
      return "Mentioned a warning sign";
    case "stopped":
      return "Asked Nadi to stop calling";
    default:
      return "In progress";
  }
}

function callRow(call) {
  const label = capitalize(call.slot_label) + " " + call.kind + " call";
  return node("li", "", call.started_label + " · " + label + " · " + outcomeText(call));
}

async function loadCalls(box) {
  box.textContent = "";
  try {
    const res = await fetch("/api/calls/recent");
    if (res.status === 403 || res.status === 404) {
      box.append(node("p", "notice", CALLS_OFF_TEXT));
      return;
    }
    if (!res.ok) throw new Error("calls " + res.status);
    const { calls } = await res.json();
    if (!calls.length) {
      box.append(node("p", "muted", "No calls yet. Press Next slot to ring the phone."));
      return;
    }
    const list = node("ul", "call-log");
    for (const call of calls) list.append(callRow(call));
    box.append(list);
  } catch (err) {
    console.error(err);
    box.append(node("p", "notice", "Could not load recent calls."));
  }
}

const TOAST_MS = 6000;

// The simulated caregiver notification: what Nadi would send the caregiver, shown as it happens.
function showToast(text) {
  for (const old of document.querySelectorAll(".toast")) old.remove();
  const toast = node("div", "toast", text);
  toast.setAttribute("role", "status");
  document.body.append(toast);
  setTimeout(() => toast.remove(), TOAST_MS);
}

// The Setup call card reports the patient's answer about calls, not dose adherence, so it is shown without the
// caregiver-view consent: the caregiver has to be told when the patient says no (D-05).
async function loadSetup(box) {
  try {
    const res = await fetch("/api/setup/status");
    if (!res.ok) throw new Error("setup " + res.status);
    const data = await res.json();
    box.textContent = "";
    const rows = [["Status", data.label]];
    if (data.at_label) rows.push(["When", data.at_label]);
    box.append(kv(rows));
    if (data.alert) {
      box.append(node("p", "notice", data.alert.message));
    } else if (data.calls_stopped) {
      box.append(node("p", "notice", "Calls are stopped. Nadi will not place any call until the demo is reset."));
    }
  } catch (err) {
    console.error(err);
    box.textContent = "";
    box.append(node("p", "notice", "Could not load the setup call."));
  }
}

function setupCard() {
  const box = node("div", "");
  box.id = "setup-call";
  loadSetup(box);
  for (const type of ["setup.changed", "alert.created", "call.ended", "calls.reset"]) {
    onEvent(type, () => {
      if (box.isConnected) loadSetup(box);
    });
  }
  onEvent("alert.created", (data) => {
    if (box.isConnected && data && data.message) showToast("Nadi: " + data.message);
  });
  return card("Setup call", box);
}

const ALERTS_HIDDEN_TEXT =
  "Caregiver view is off, so missed-dose alerts are hidden. Warning signs and stop requests are always shown.";

function alertRow(alert, box) {
  const classes = ["alert-row"];
  if (alert.kind === "warning") classes.push("alert--warning");
  if (alert.acknowledged) classes.push("alert--acknowledged");
  const row = node("li", classes.join(" "));
  row.append(node("strong", "alert-kind", alert.kind_label));
  row.append(node("span", "alert-message", alert.message));
  row.append(node("span", "muted alert-when", alert.created_label));
  if (alert.acknowledged) {
    row.append(node("span", "muted", "Acknowledged " + alert.acknowledged_label));
  } else {
    const button = node("button", "btn btn--ghost", "Acknowledge");
    button.type = "button";
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        const res = await fetch("/api/alerts/" + alert.id + "/acknowledge", { method: "POST" });
        if (!res.ok) throw new Error("acknowledge " + res.status);
      } catch (err) {
        console.error(err);
      }
      loadAlerts(box);
    });
    row.append(button);
  }
  return row;
}

async function loadAlerts(box) {
  try {
    const res = await fetch("/api/alerts");
    if (!res.ok) throw new Error("alerts " + res.status);
    const { alerts, hidden_by_consent } = await res.json();
    box.textContent = "";
    if (hidden_by_consent) box.append(node("p", "notice", ALERTS_HIDDEN_TEXT));
    if (!alerts.length) {
      box.append(node("p", "muted", "No alerts"));
      return;
    }
    const list = node("ul", "alert-list");
    for (const alert of alerts) list.append(alertRow(alert, box));
    box.append(list);
  } catch (err) {
    console.error(err);
    box.textContent = "";
    box.append(node("p", "notice", "Could not load alerts."));
  }
}

function alertsCard() {
  const box = node("div", "");
  box.id = "alerts";
  loadAlerts(box);
  for (const type of ["alert.created", "alert.acknowledged", "dose.changed", "calls.reset"]) {
    onEvent(type, () => {
      if (box.isConnected) loadAlerts(box);
    });
  }
  return card("Alerts", box);
}

// One line per ring group of today, laid out by the server: "21:00 · after dinner: Dolo 650 (1 tablet) — Pending".
function todayLine(dose) {
  const medicines = dose.medicines.map((m) => m.name + " (" + m.count_label + ")").join(", ");
  return node("li", "today-dose", dose.time_label + " · " + dose.when_label + ": " + medicines + " — " + dose.status_label);
}

async function loadToday(box) {
  try {
    const res = await fetch("/api/doses/today");
    if (res.status === 403 || res.status === 404) {
      box.textContent = "";
      box.append(node("p", "notice", CALLS_OFF_TEXT));
      return;
    }
    if (!res.ok) throw new Error("today " + res.status);
    const view = await res.json();
    box.textContent = "";
    box.append(node("p", "muted", view.day_label));
    if (!view.doses.length) {
      box.append(node("p", "muted", view.empty_reason));
      return;
    }
    const list = node("ul", "call-log");
    for (const dose of view.doses) list.append(todayLine(dose));
    box.append(list);
  } catch (err) {
    console.error(err);
    box.textContent = "";
    box.append(node("p", "notice", "Could not load today's doses."));
  }
}

function todayCard() {
  const box = node("div", "");
  box.id = "today-doses";
  loadToday(box);
  for (const type of ["dose.changed", "call.ended", "call.incoming", "calls.reset", "clock.changed"]) {
    onEvent(type, () => {
      if (box.isConnected) loadToday(box);
    });
  }
  return card("Today's doses", box);
}

function upcomingCard() {
  const box = node("div", "");
  box.id = "upcoming-doses";
  mountUpcoming(box);
  return card("Upcoming doses", box);
}

function renderDashboard(body, data) {
  const p = data.patient;
  if (!p) {
    const empty = node("div", "card");
    empty.append(node("p", "", "No patient profile yet"));
    const link = node("a", "btn btn--primary", "Set up a patient");
    link.href = "/setup";
    empty.append(link);
    body.append(empty, upcomingCard());
    return;
  }

  body.append(
    alertsCard(),
    setupCard(),
    upcomingCard(),
    todayCard(),
    card(
      "Patient",
      kv([
        ["Name", p.name],
        ["Language", LANGUAGE_NAMES[p.language] || p.language],
        ...MEALS.map(([key, label]) => [label, p.meal_times[key]]),
      ]),
    ),
    card("Caregiver", kv([["Name", p.caregiver_name], ["Phone", maskPhone(p.caregiver_phone)]])),
    card(
      "Consents",
      kv([
        ["Patient agrees to calls", yesNo(p.consent_calls)],
        ["Caregiver may see adherence", yesNo(p.consent_caregiver_view)],
        ["Recorded", formatIst(p.consent_recorded_at)],
      ]),
    ),
  );

  const callsBox = node("div", "");
  callsBox.id = "recent-calls";
  body.append(card("Recent calls", callsBox));
  loadCalls(callsBox);
  for (const type of ["call.incoming", "call.ended", "calls.reset"]) {
    onEvent(type, () => {
      if (callsBox.isConnected) loadCalls(callsBox);
    });
  }
}

export async function mountDashboard(el) {
  el.textContent = "";
  const heading = node("h2", "", "Dashboard");
  const body = node("div", "stack");
  body.id = "dashboard-body";
  el.append(heading, body);

  let data = null;
  try {
    const res = await fetch("/api/patient");
    if (!res.ok) throw new Error("patient " + res.status);
    data = await res.json();
  } catch (err) {
    console.error(err);
    body.append(node("p", "notice", "Could not load the patient profile."));
    return;
  }
  renderDashboard(body, data);
}
