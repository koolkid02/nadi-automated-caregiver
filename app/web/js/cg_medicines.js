// Medicines screen (design/screens/Medicines.dc.html). Everything shown comes from GET /api/medicines.
// Server strings go in with textContent only (el / mount), never innerHTML.
import { fetchJson, el, mount, errorState, loadingState, mountNav, lang, label, formatIsoTime, badge } from "./cg_common.js";

const SVG_NS = "http://www.w3.org/2000/svg";

// Screen copy. English and Hindi only; the patient's own words come from the API untouched.
const L = {
  titleOf: { en: "{name}'s medicines", hi: "{name} की दवाइयाँ" },
  titleFallback: { en: "Your medicines", hi: "आपकी दवाइयाँ" },
  fromDoctor: { en: "From {doctor}'s prescription{when}", hi: "{doctor} की पर्ची से{when}" },
  fromYou: { en: "From your prescription{when}", hi: "आपकी पर्ची से{when}" },
  confirmed: { en: " · confirmed by you", hi: " · आपने पुष्टि की" },
  asked: { en: "{name} asked · {time}", hi: "{name} ने पूछा · {time}" },
  someone: { en: "Patient", hi: "मरीज़" },
  checked: { en: "Nadi checked: {reason}", hi: "Nadi ने जाँचा: {reason}" },
  approve: { en: "Approve reorder", hi: "दोबारा मंगवाएँ" },
  notNow: { en: "Not now", hi: "अभी नहीं" },
  failed: { en: "Could not update this. Try again.", hi: "यह अपडेट नहीं हो सका। फिर कोशिश करें।" },
  addRx: { en: "Add a new prescription", hi: "नई पर्ची जोड़ें" },
  refillSoon: { en: "Refill soon", hi: "जल्द दोबारा लें" },
  outOfStock: { en: "Out of stock", hi: "स्टॉक खत्म" },
  oneLeft: { en: "1 tablet left", hi: "1 गोली बाकी" },
  tabletsLeft: { en: "{n} tablets left", hi: "{n} गोलियाँ बाकी" },
  ranOut: { en: "ran out", hi: "खत्म हो गई" },
  oneDay: { en: "about 1 day", hi: "लगभग 1 दिन" },
  days: { en: "about {n} days", hi: "लगभग {n} दिन" },
  asNeeded: { en: "When needed", hi: "ज़रूरत पर" },
  empty: { en: "No medicines yet. Add a prescription to start.", hi: "अभी कोई दवा नहीं है। शुरू करने के लिए पर्ची जोड़ें।" },
  note: {
    en: "Purposes are general. Nadi never changes doses; ask the doctor or pharmacist about changes.",
    hi: "उद्देश्य सामान्य हैं। Nadi कभी खुराक नहीं बदलता; बदलाव के लिए डॉक्टर या फ़ार्मासिस्ट से पूछें।",
  },
};

const MEAL = {
  breakfast: { en: "Morning", hi: "सुबह" },
  lunch: { en: "Afternoon", hi: "दोपहर" },
  dinner: { en: "Night", hi: "रात" },
  bedtime: { en: "Bedtime", hi: "सोने से पहले" },
};
// food_rule is AC (before food) or PC (after food); a single-meal timing names the meal.
const FOOD = { AC: { en: "before food", hi: "खाने से पहले" }, PC: { en: "after food", hi: "खाने के बाद" } };
const FOOD_BY_MEAL = {
  breakfast: { AC: { en: "before breakfast", hi: "नाश्ते से पहले" }, PC: { en: "after breakfast", hi: "नाश्ते के बाद" } },
  lunch: { AC: { en: "before lunch", hi: "दोपहर के खाने से पहले" }, PC: { en: "after lunch", hi: "दोपहर के खाने के बाद" } },
  dinner: { AC: { en: "before dinner", hi: "रात के खाने से पहले" }, PC: { en: "after dinner", hi: "रात के खाने के बाद" } },
};

const state = { data: null, placed: null }; // placed: {refill, text} after an approve that returned result_text

function fill(text, vars = {}) {
  return Object.entries(vars).reduce((s, [k, v]) => s.replace(`{${k}}`, String(v)), text);
}

function say(map, language, vars) {
  return fill(label(map, language), vars);
}

function svgEl(tag, attrs) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  return node;
}

function cameraIcon() {
  const svg = svgEl("svg", { width: 18, height: 18, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" });
  svg.append(svgEl("rect", { x: 3, y: 7, width: 18, height: 13, rx: 2 }), svgEl("circle", { cx: 12, cy: 13.5, r: 3.5 }), svgEl("path", { d: "M8 7l1.5-3h5L16 7" }));
  return svg;
}

const fmtNum = (n) => String(Math.round(n * 10) / 10);

function leftText(n, language) {
  return n === 1 ? label(L.oneLeft, language) : fill(label(L.tabletsLeft, language), { n: fmtNum(n) });
}

function daysText(days, language) {
  const n = Math.max(1, Math.round(days));
  return n === 1 ? label(L.oneDay, language) : fill(label(L.days, language), { n });
}

function rxDate(iso, language) {
  const d = new Date(iso);
  if (!iso || isNaN(d)) return "";
  return new Intl.DateTimeFormat(language === "hi" ? "hi-IN" : "en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short" }).format(d);
}

function subtitle(data, language) {
  const rx = data.prescription;
  if (!rx) return "";
  const date = rxDate(rx.date, language);
  const when = date ? `, ${date}` : "";
  const doctor = (rx.doctor || "").trim();
  let text = doctor ? say(L.fromDoctor, language, { doctor, when }) : say(L.fromYou, language, { when });
  if (rx.confirmed_by_voice) text += label(L.confirmed, language);
  return text;
}

function foodText(m, language) {
  const code = m.food_rule;
  if (code !== "AC" && code !== "PC") return "";
  const timing = Array.isArray(m.timing) ? m.timing : [];
  const byMeal = timing.length === 1 ? FOOD_BY_MEAL[timing[0].meal] : undefined;
  return label(byMeal ? byMeal[code] : FOOD[code], language);
}

function medicineCard(m, language) {
  const flagged = m.badge === "refill_soon" || m.badge === "out_of_stock";
  const card = el("section", "cg-card cg-med");

  const head = el("div", "cg-row between cg-med-head");
  head.append(el("h2", "cg-med-name", m.strength ? `${m.name} ${m.strength}` : m.name));
  if (m.badge === "refill_soon") head.append(badge(label(L.refillSoon, language), "warning"));
  else if (m.badge === "out_of_stock") head.append(badge(label(L.outOfStock, language), "urgent"));
  card.append(head);

  const generic = (m.generic_name || "").trim();
  const sub = [generic ? generic.charAt(0).toUpperCase() + generic.slice(1) : "", m.purpose || ""].filter(Boolean).join(" · ");
  if (sub) card.append(el("p", "cg-med-purpose", sub));

  const chips = el("div", "cg-med-chips");
  if (m.is_sos) chips.append(el("span", "cg-med-chip", label(L.asNeeded, language)));
  for (const slot of Array.isArray(m.timing) ? m.timing : []) {
    const meal = MEAL[slot.meal];
    if (!meal) continue;
    const count = Number(slot.count) > 1 ? ` ×${Number(slot.count)}` : "";
    chips.append(el("span", "cg-med-chip", label(meal, language) + count));
  }
  const food = foodText(m, language);
  if (food) chips.append(el("span", "cg-med-food", food));
  if (chips.childNodes.length) card.append(chips);

  const hasStock = typeof m.stock_left === "number";
  if (hasStock) {
    const left = m.stock_left;
    const stock = el("div", "cg-med-stock");
    stock.append(el("span", "", leftText(left, language)));
    if (left <= 0) stock.append(el("span", "", label(L.ranOut, language)));
    else if (typeof m.days_left === "number") stock.append(el("span", "", daysText(m.days_left, language)));
    card.append(stock);
  }
  if (typeof m.stock_pct === "number") {
    const track = el("div", "cg-med-track");
    const bar = el("div", "cg-med-fill" + (flagged ? " flagged" : ""));
    bar.style.width = `${Math.max(0, Math.min(100, m.stock_pct))}%`;
    track.append(bar);
    card.append(track);
  }
  return card;
}

function refillCard(refill, placed, language) {
  const card = el("section", "cg-card warning cg-refill");
  const name = (state.data.patient_name || "").trim() || label(L.someone, language);
  card.append(el("p", "cg-refill-who", say(L.asked, language, { name, time: formatIsoTime(refill.created_at) })));
  card.append(el("h2", "cg-refill-quote", `"${refill.quote || ""}"`));
  if (refill.quote_en && refill.quote_en !== refill.quote) card.append(el("p", "cg-refill-body", `"${refill.quote_en}"`));
  if (refill.reason) card.append(el("p", "cg-refill-body", say(L.checked, language, { reason: refill.reason })));

  if (placed) {
    card.append(el("p", "cg-med-done", placed.text));
    return card;
  }
  const row = el("div", "cg-refill-actions");
  const errorBox = el("p", "cg-med-error");
  errorBox.hidden = true;
  errorBox.setAttribute("role", "alert");
  const approve = el("button", "cg-btn cg-med-action", label(L.approve, language), { type: "button" });
  const notNow = el("button", "cg-btn secondary cg-med-action cg-med-notnow", label(L.notNow, language), { type: "button" });
  const buttons = [approve, notNow];
  approve.addEventListener("click", () => act(refill, "approve", buttons, errorBox));
  notNow.addEventListener("click", () => act(refill, "skip", buttons, errorBox));
  row.append(approve, notNow);
  card.append(row, errorBox);
  return card;
}

async function act(refill, action, buttons, errorBox) {
  buttons.forEach((b) => { b.disabled = true; });
  errorBox.hidden = true;
  const res = await fetchJson(`/api/alerts/${refill.id}/action`, { method: "POST", body: { action } });
  if (!res.ok) {
    buttons.forEach((b) => { b.disabled = false; });
    errorBox.textContent = res.error || label(L.failed);
    errorBox.hidden = false;
    return;
  }
  const text = res.data && res.data.result_text;
  if (action === "approve" && text) {
    state.placed = { refill, text };
    return paint();
  }
  state.placed = null;
  return render();
}

function paintHeader(data, language) {
  const header = document.getElementById("cg-header");
  if (!header) return;
  const name = (data.patient_name || "").trim();
  const nodes = [
    el("span", "cg-brand", "nadi"),
    el("h1", "cg-title", name ? say(L.titleOf, language, { name }) : label(L.titleFallback, language)),
  ];
  const sub = subtitle(data, language);
  if (sub) nodes.push(el("p", "cg-sub", sub));
  mount(header, nodes);
}

function paint() {
  const data = state.data;
  const language = lang();
  const app = document.getElementById("app");
  paintHeader(data, language);

  const children = [];
  const refill = data.refill_request || null;
  if (refill) {
    const placed = state.placed && state.placed.refill.id === refill.id ? state.placed : null;
    children.push(refillCard(refill, placed, language));
  }
  const link = el("a", "cg-med-add", null, { href: "/app" });
  link.append(cameraIcon(), document.createTextNode(label(L.addRx, language)));
  children.push(link);

  const meds = Array.isArray(data.medicines) ? data.medicines : [];
  if (!meds.length) children.push(el("p", "cg-state", label(L.empty, language)));
  else for (const m of meds) children.push(medicineCard(m, language));

  children.push(el("p", "cg-med-note", label(L.note, language)));
  mount(app, children);
}

async function render() {
  const app = document.getElementById("app");
  mount(app, loadingState());
  const res = await fetchJson("/api/medicines");
  if (!res.ok) return mount(app, errorState(res.error, render));
  state.data = res.data;
  paint();
}

mountNav("medicines");
render();
