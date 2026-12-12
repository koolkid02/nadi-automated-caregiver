import { fetchJson, el, mount, errorState, loadingState, mountNav, label, lang, formatTime, t } from "./cg_common.js";

const TILE_NAME = {
  breakfast: { en: "Breakfast", hi: "नाश्ता" },
  lunch: { en: "Lunch", hi: "दोपहर का खाना" },
  dinner: { en: "Dinner", hi: "रात का खाना" },
  walk: { en: "Walk", hi: "सैर" },
  water: { en: "Water", hi: "पानी" },
  medicines: { en: "Medicines", hi: "दवाइयाँ" },
};
const MEAL_NAME = {
  breakfast: { en: "Breakfast", hi: "नाश्ता" },
  lunch: { en: "Lunch", hi: "दोपहर का खाना" },
  dinner: { en: "Dinner", hi: "रात का खाना" },
  bedtime: { en: "Night tablet", hi: "सोने से पहले की दवा" },
};
const LANG_NAME = { en: { en: "English", hi: "अंग्रेज़ी" }, hi: { en: "Hindi", hi: "हिंदी" } };
const ALERT_NOTE_HI = "आपको अलर्ट तभी मिलता है जब कोई खाना छूटता है। सैर और पानी बस दर्ज होते हैं।";
const ALERT_POLICY = "meal_missed_only";
const DEFAULT_NOTE = { en: "You get an alert only when a meal is missed. Walks and water are just logged.", hi: ALERT_NOTE_HI };
const MEALS = ["breakfast", "lunch", "dinner"];

/** Header: brand (kept from the page) plus the title and the subtitle naming the patient's language. */
function renderHeader(data, ui) {
  const header = document.getElementById("cg-header");
  if (!header) return;
  const name = data.patient_name || label({ en: "Patient", hi: "मरीज़" }, ui);
  const langName = LANG_NAME[data.language] ? label(LANG_NAME[data.language], ui) : "";
  const sub = langName
    ? label({ en: `Nadi checks in by voice, in ${langName}`, hi: `नादी आवाज़ से हाल पूछता है, ${langName} में` }, ui)
    : label({ en: "Nadi checks in by voice", hi: "नादी आवाज़ से हाल पूछता है" }, ui);
  const title = el("h1", "cg-title", label({ en: `${name}'s day`, hi: `${name} का दिन` }, ui));
  const subtitle = el("p", "cg-sub", sub);
  mount(header, el("span", "cg-brand", "nadi"), title, subtitle);
}

/** The doctor-visit button, with the clipboard icon the design uses. */
function visitLink(ui) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  for (const [k, v] of Object.entries({ width: 18, height: 18, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) svg.setAttribute(k, v);
  const rect = document.createElementNS(NS, "rect");
  for (const [k, v] of Object.entries({ x: 5, y: 3, width: 14, height: 18, rx: 2 })) rect.setAttribute(k, String(v));
  svg.append(rect);
  for (const d of ["M9 8h6M9 12h6M9 16h3"]) {
    const p = document.createElementNS(NS, "path");
    p.setAttribute("d", d);
    svg.append(p);
  }
  const a = el("a", "act-visit", null, { href: "/visit-prep" });
  a.append(svg, document.createTextNode(label({ en: "Prepare for doctor visit", hi: "डॉक्टर से मिलने की तैयारी" }, ui)));
  return a;
}

function tile(name, status, tone, sub, extra = {}) {
  const node = el("div", "cg-stat act-tile" + (extra.missed ? " missed" : ""));
  node.append(el("span", "act-tile-name", name), el("span", `act-tile-status${tone ? " " + tone : ""}`, status));
  if (sub) node.append(el("span", "act-tile-sub", sub));
  if (extra.link) node.append(extra.link);
  return node;
}

/** One tile per row from the API, in API order. */
function tileNode(row, ui) {
  const name = label(TILE_NAME[row.key] || { en: row.key, hi: row.key }, ui);
  if (MEALS.includes(row.key)) {
    if (row.state === "eaten") {
      return tile(name, label({ en: "Eaten", hi: "खाया" }, ui), "teal", formatTime(row.time));
    }
    if (row.state === "missed") {
      const sub = formatTime(row.time) + (row.alerted ? label({ en: " · you were alerted", hi: " · आपको अलर्ट भेजा गया" }, ui) : "");
      return tile(name, label({ en: "Not eaten", hi: "नहीं खाया" }, ui), "urgent", sub, { missed: true });
    }
    return tile(name, label({ en: `Check at ${formatTime(row.time)}`, hi: `${formatTime(row.time)} पर जाँच` }, ui), "", null);
  }
  if (row.key === "walk") {
    return row.state === "walked"
      ? tile(name, label({ en: "Walked", hi: "टहले" }, ui), "teal", formatTime(row.time))
      : tile(name, label({ en: "Not yet", hi: "अभी नहीं" }, ui), "", null);
  }
  if (row.key === "water") {
    return row.state === "drank"
      ? tile(name, label({ en: "Drank", hi: "पिया" }, ui), "teal", formatTime(row.time))
      : tile(name, label({ en: "Not yet", hi: "अभी नहीं" }, ui), "", null);
  }
  if (row.key === "medicines") {
    const v = row.value || { taken: 0, total: 0 };
    const status = label({ en: `${v.taken} of ${v.total} taken`, hi: `${v.total} में से ${v.taken} लीं` }, ui);
    const link = el("a", "act-link", label({ en: "see Medicines", hi: "दवाइयाँ देखें" }, ui), { href: "/medicines" });
    return tile(name, status, row.state === "none" ? "" : "teal", null, { link });
  }
  return tile(name, String(row.state || ""), "", null);
}

function alertNote(note, ui) {
  const text = note && note.policy === ALERT_POLICY && ui === "hi" ? ALERT_NOTE_HI : note && note.text ? note.text : label(DEFAULT_NOTE, ui);
  return el("p", "act-note", text);
}

function nextCard(next, ui) {
  if (!next) return null;
  const parts = [formatTime(next.time), label(MEAL_NAME[next.meal] || { en: next.meal, hi: next.meal }, ui)];
  if (next.day === "tomorrow") parts.push(t("tomorrow", ui));
  const card = el("section", "cg-card tint act-next");
  card.append(el("span", "act-next-label", label({ en: "Next check-in", hi: "अगली बातचीत" }, ui)), el("span", "act-next-time", parts.join(" · ")));
  return card;
}

function checkinCard(c, data, ui) {
  const missed = c.kind === "meal" && c.value === "skipped";
  const mealName = c.meal && MEAL_NAME[c.meal] ? label(MEAL_NAME[c.meal], ui) : null; // "Breakfast", else the generic words
  let title;
  if (missed) {
    const head = mealName ? (ui === "hi" ? `${mealName} छूटा` : `${mealName} skipped`) : label({ en: "Missed meal", hi: "खाना छूटा" }, ui);
    title = head + (c.alert_sent ? label({ en: " · alert sent", hi: " · अलर्ट भेजा गया" }, ui) : "");
  } else if (c.kind === "meal") {
    title = mealName ? (ui === "hi" ? `${mealName} दर्ज` : `${mealName} logged`) : label({ en: "Meal logged", hi: "खाना दर्ज" }, ui);
  } else if (c.kind === "walk") {
    title = label({ en: "Walk logged", hi: "सैर दर्ज" }, ui);
  } else if (c.kind === "water") {
    title = label({ en: "Water logged", hi: "पानी दर्ज" }, ui);
  } else {
    title = label({ en: "Feeling logged", hi: "हाल दर्ज" }, ui);
  }

  const card = el("section", "cg-card act-checkin");
  const head = el("div", "cg-row between act-checkin-head");
  head.append(el("span", "act-checkin-title" + (missed ? " urgent" : ""), title), el("span", "act-checkin-time", formatTime(c.time)));
  card.append(head);

  if (c.nadi_line) {
    const p = el("p", "act-line");
    p.append(el("span", "act-who", "Nadi:"), document.createTextNode(` "${c.nadi_line}"`));
    card.append(p);
  }
  if (c.patient_line) {
    const who = data.patient_nickname || data.patient_name || label({ en: "Patient", hi: "मरीज़" }, ui);  // the family's nickname (setup), else the name
    const p = el("p", "act-line patient");
    p.append(el("span", "act-who", `${who}:`), document.createTextNode(` "${c.patient_line}"`));
    if (c.patient_line_lang && c.patient_line_lang !== "en" && c.patient_line_en) {
      p.append(document.createTextNode(` (${c.patient_line_en})`));
    }
    card.append(p);
  }
  return card;
}

async function render() {
  const app = document.getElementById("app");
  const ui = lang();
  mount(app, loadingState(ui));
  const res = await fetchJson("/api/activity");
  if (!res.ok) return mount(app, errorState(res.error, render, ui));
  const data = res.data || {};
  renderHeader(data, ui);

  const checkins = data.checkins || [];
  const heading = el("h2", "cg-h2", label({ en: "Today's check-ins", hi: "आज की बातचीत" }, ui));
  const list = checkins.length
    ? checkins.map((c) => checkinCard(c, data, ui))
    : [el("p", "act-empty", label({ en: "No check-ins yet today.", hi: "आज अभी कोई बातचीत नहीं हुई।" }, ui))];

  const grid = el("div", "act-grid");
  grid.replaceChildren(...(data.tiles || []).map((row) => tileNode(row, ui)));

  mount(app, visitLink(ui), grid, alertNote(data.alert_note, ui), nextCard(data.next_checkin, ui), heading, ...list);
}

mountNav("activity");
render();
