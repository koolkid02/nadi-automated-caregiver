// Caregiver dashboard: saved profile, caregiver and the two separate consents.
// DOM is built with createElement/textContent only.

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

function renderDashboard(body, data) {
  const p = data.patient;
  if (!p) {
    const empty = node("div", "card");
    empty.append(node("p", "", "No patient profile yet"));
    const link = node("a", "btn btn--primary", "Set up a patient");
    link.href = "/setup";
    empty.append(link);
    body.append(empty);
    return;
  }

  body.append(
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
