import { fetchJson, el, mount, label, lang, loadingState, errorState, mountNav, formatIsoTime, formatTime } from "./cg_common.js";

// UI labels only. Everything about the patient (names, alerts, quotes, times, counts, order text) comes from the API.
const COPY = {
  needsHead: { en: "Needs you now", hi: "अभी आपकी ज़रूरत है" },
  earlierHead: { en: "Earlier today", hi: "आज पहले" },
  dosesLabel: { en: "Doses today", hi: "आज की खुराकें" },
  dosesValue: { en: "{taken} of {total} taken", hi: "{total} में से {taken} ली गईं" },
  needsLabel: { en: "Needs you", hi: "आपकी ज़रूरत" },
  needsOne: { en: "1 alert", hi: "1 अलर्ट" },
  needsMany: { en: "{n} alerts", hi: "{n} अलर्ट" },
  medicinesCount: { en: "{n} medicines", hi: "{n} दवाइयाँ" },
  hidden: { en: "Some details are hidden until the patient allows caregiver view.", hi: "मरीज़ की अनुमति मिलने तक कुछ जानकारी छिपी है।" },
  empty: { en: "Nothing needs you right now.", hi: "अभी आपको कुछ करने की ज़रूरत नहीं है।" },
  kUrgent: { en: "Urgent", hi: "ज़रूरी" },
  kMeal: { en: "Missed meal", hi: "छूटा हुआ खाना" },
  kRefill: { en: "Refill", hi: "दवा दोबारा मंगवाएँ" },
  kMissed: { en: "Missed dose", hi: "छूटी हुई खुराक" },
  kPattern: { en: "Pattern noticed", hi: "एक पैटर्न दिखा" },
  kFlag: { en: "Check with the doctor or pharmacist", hi: "डॉक्टर या फार्मासिस्ट से पूछें" },
  call: { en: "Call", hi: "कॉल करें" },
  handled: { en: "Mark handled", hi: "हो गया" },
  approve: { en: "Approve reorder", hi: "दोबारा मंगवाएँ" },
  notNow: { en: "Not now", hi: "अभी नहीं" },
  orderSaved: { en: "Order request saved.", hi: "ऑर्डर का अनुरोध सहेजा गया।" },
  skipped: { en: "Okay. Nadi will remind you again tomorrow.", hi: "ठीक है। Nadi कल फिर याद दिलाएगा।" },
  tookIt: { en: "She took it", hi: "ले ली है" },
  tookDone: { en: "Marked as taken by you", hi: "आपने ली हुई दर्ज की" },
  moveTo: { en: "Move to {time}", hi: "{time} पर ले जाएँ" },
  keepAt: { en: "Keep {time}", hi: "{time} ही रखें" },
  noteEarlier: { en: "Note: remind earlier", hi: "दर्ज करें: पहले याद दिलाएँ" },
  keepAsIs: { en: "Keep as is", hi: "जैसा है वैसा रखें" },
  patternMoved: { en: "Reminder moved to {time}.", hi: "याद दिलाना {time} पर कर दिया गया।" },
  patternNoted: { en: "Noted for the next schedule. Reminder times have not changed.", hi: "अगले शेड्यूल के लिए दर्ज किया गया। याद दिलाने का समय नहीं बदला है।" },
  patternKept: { en: "Choice saved: keeping the current reminder.", hi: "पसंद सहेज ली गई: मौजूदा याद दिलाना रहेगा।" },
  detailPharmacy: { en: "Pharmacy", hi: "फ़ार्मेसी" },
  detailPartner: { en: "Partner pharmacy", hi: "पार्टनर फ़ार्मेसी" },
  detailRx: { en: "Prescription", hi: "पर्ची" },
  detailCost: { en: "Estimated cost", hi: "अनुमानित लागत" },
  taken: { en: "Taken", hi: "ली गई" },
};

const SVG_NS = "http://www.w3.org/2000/svg";
const PATHS = {
  urgent: ["M12 3 L22 20 H2 Z", "M12 10v4", "M12 17h.01"],
  meal: ["M7 3v8a2 2 0 0 0 4 0V3M9 11v10M16 3c-1.7 0-3 2-3 5s1 4 3 4v9"],
  refill: ["M4.5 12.5l8-8a4.95 4.95 0 0 1 7 7l-8 8a4.95 4.95 0 0 1-7-7z", "M8.5 8.5l7 7"],
  missed: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 7v5l3 2"],
  pattern: ["M3 17l6-6 4 4 8-8", "M14 7h7v7"],
  check: ["M5 12l5 5L20 7"],
};

// Screen state. A refill answer leaves the open list; the server keeps it under "Earlier today" with its status and
// order text, so a confirmation survives a reload. pinned stays empty (kept so the card code reads one shape).
const state = { data: null, pinned: new Map(), errors: new Map(), busy: new Set() };

/** Pick the language text, then fill {vars}. */
function fill(map, vars = {}) {
  let s = label(map);
  for (const [k, v] of Object.entries(vars)) s = s.replace(`{${k}}`, String(v));
  return s;
}

function svg(name, size = 18, width = 2) {
  const node = document.createElementNS(SVG_NS, "svg");
  const attrs = { width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": width, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" };
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  for (const d of PATHS[name] || []) {
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("d", d);
    node.append(p);
  }
  return node;
}

/** "2026-12-11" -> "Thu, 11 Dec" (IST), in the active language. */
function fmtDate(ymd) {
  if (!ymd) return "";
  const d = new Date(ymd + "T12:00:00+05:30");
  if (isNaN(d)) return "";
  return new Intl.DateTimeFormat(lang() === "hi" ? "hi-IN" : "en-IN", { timeZone: "Asia/Kolkata", weekday: "short", day: "numeric", month: "short" }).format(d);
}

/** tone is the colour class (urgent, warning, info or ""), icon is a key of PATHS. */
function kicker(tone, icon, text, time) {
  const k = el("div", "cg-kicker " + tone);
  k.append(svg(icon), el("span", "", text));
  if (time) k.append(el("span", "cg-kicker-time", time));
  return k;
}

function actionRow(...nodes) {
  const row = el("div", "cg-actions");
  row.append(...nodes.filter(Boolean));
  return row;
}

function statCell(name, value, urgent) {
  const box = el("div", "cg-stat");
  box.append(el("span", "cg-stat-label", name), el("span", "cg-stat-value" + (urgent ? " urgent" : ""), value));
  return box;
}

/** Call link only when the API gives a caregiver phone (header.caregiver_phone); null hides the button. */
function callLink(cls) {
  const phone = state.data && state.data.header && state.data.header.caregiver_phone;
  const digits = phone ? String(phone).replace(/[^\d+]/g, "") : "";
  if (!digits) return null;
  return el("a", "cg-action " + cls, label(COPY.call), { href: "tel:" + digits });
}

/** "Dr. Iyer, 2 Nov": doctor and a localised date from the API's ISO day; the API's own line when it has no parts. */
function rxLine(d) {
  const date = d.prescription_date ? new Date(d.prescription_date + "T12:00:00+05:30") : null;
  const when = date && !isNaN(date)
    ? new Intl.DateTimeFormat(lang() === "hi" ? "hi-IN" : "en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short" }).format(date)
    : "";
  return [d.prescription_doctor, when].filter(Boolean).join(", ") || d.prescription || "";
}

/** The design's detail rows under a refill: pharmacy, prescription, estimated cost. */
function detailRows(d) {
  if (!d) return null;
  const box = el("div", "cg-details");
  const add = (name, value) => {
    const r = el("div", "");
    r.append(el("span", "", name), el("span", "", value));
    box.append(r);
  };
  if (d.pharmacy) add(label(COPY.detailPharmacy), d.pharmacy === "Partner pharmacy" ? label(COPY.detailPartner) : d.pharmacy);
  const rx = rxLine(d);
  if (rx) add(label(COPY.detailRx), rx);
  if (d.estimated_cost) add(label(COPY.detailCost), d.estimated_cost);
  return box;
}

function appendQuote(c, a) {
  if (a.quote) c.append(el("p", "cg-quote", "“" + a.quote + "”"));
  if (a.quote && a.quote_lang && a.quote_lang !== "en" && a.quote_en) c.append(el("p", "cg-quote-en", "“" + a.quote_en + "”"));
}

function appendError(c, a) {
  if (state.errors.has(a.id)) c.append(el("p", "cg-inline-error", state.errors.get(a.id)));
}

/** POST the action, then refetch so the header counts and lists come from the server. */
async function runAction(a, action, buttons) {
  if (state.busy.has(a.id)) return;
  state.busy.add(a.id);
  state.errors.delete(a.id);
  buttons.forEach((b) => { b.disabled = true; });
  const res = await fetchJson(`/api/alerts/${a.id}/action`, { method: "POST", body: { action } });
  state.busy.delete(a.id);
  if (!res.ok) {
    state.errors.set(a.id, res.error);
    return render();
  }
  await load();
}

function actionButton(text, cls, a, action) {
  const b = el("button", "cg-action " + cls, text, { type: "button" });
  b.addEventListener("click", () => runAction(a, action, [b]));
  return b;
}

function urgentCard(a) {
  const c = el("section", "cg-card urgent");
  c.append(kicker("urgent", "urgent", label(COPY.kUrgent), a.created_label));
  c.append(el("h3", "", a.title));
  appendQuote(c, a);
  if (a.body) c.append(el("p", "", a.body));
  if (a.status === "open") c.append(actionRow(callLink("urgent-call"), actionButton(label(COPY.handled), "urgent-quiet", a, "handled")));
  appendError(c, a);
  return c;
}

function mealCard(a) {
  const c = el("section", "cg-card urgent");
  c.append(kicker("urgent", "meal", label(COPY.kMeal), a.created_label));
  c.append(el("h3", "", a.title));
  appendQuote(c, a);
  if (a.body) c.append(el("p", "", a.body));
  if (a.status === "open") c.append(actionRow(callLink("call"), actionButton(label(COPY.handled), "urgent-quiet", a, "handled")));
  appendError(c, a);
  return c;
}

function refillCard(a) {
  const c = el("section", "cg-card warning");
  c.append(kicker("warning", "refill", label(COPY.kRefill), a.created_label));
  c.append(el("h3", "", a.title));
  if (a.body) c.append(el("p", "", a.body));
  const rows = detailRows(a.details);
  if (rows) c.append(rows);
  // The answer just given (pinned) or, after a reload, the status and order text the server kept.
  const pinned = state.pinned.get(a.id);
  const done = pinned || (a.status === "approved" || a.status === "skipped" ? { action: a.status === "approved" ? "approve" : "skip", result_text: a.result_text } : null);
  if (done && done.action === "approve") {
    const box = el("div", "cg-confirm");
    const head = el("div", "cg-confirm-head");
    head.append(svg("check", 16, 2.2), el("span", "", done.result_text || label(COPY.orderSaved)));
    box.append(head);
    c.append(box);
  } else if (done && done.action === "skip") {
    c.append(el("span", "cg-note info", label(COPY.skipped)));
  } else if (a.status === "open") {
    c.append(actionRow(actionButton(label(COPY.approve), "", a, "approve"), actionButton(label(COPY.notNow), "quiet", a, "skip")));
  }
  appendError(c, a);
  return c;
}

function missedCard(a) {
  const c = el("section", "cg-card compact");
  c.append(kicker("", "missed", label(COPY.kMissed), a.created_label));
  c.append(el("h3", "", a.title));
  if (a.body) c.append(el("p", "", a.body));
  if (a.status === "open") c.append(actionRow(callLink("call"), actionButton(label(COPY.tookIt), "quiet", a, "took")));
  else if (a.status === "handled") c.append(el("span", "cg-note done", label(COPY.tookDone)));
  appendError(c, a);
  return c;
}

function flagCard(a) {
  // A profile flag (allergy, condition or diet against a medicine or meal): the text already says to check with the doctor or
  // pharmacist, in both languages. It never says anything is safe.
  const c = el("section", "cg-card " + (a.severity === "info" ? "compact" : "warning"));
  c.append(kicker(a.severity === "info" ? "info" : "warning", "urgent", label(COPY.kFlag), a.created_label));
  c.append(el("h3", "", label({ en: a.title, hi: a.title_hi || a.title })));
  const body = label({ en: a.body, hi: a.body_hi || a.body });
  if (body) c.append(el("p", "", body));
  if (a.status === "open") c.append(actionRow(actionButton(label(COPY.handled), "quiet", a, "handled")));
  appendError(c, a);
  return c;
}

function messageCard(a) {
  // Something Amma asked Nadi to pass on (or Nadi could not answer): her own words, with an English gloss for a Hindi quote.
  const c = el("section", "cg-card compact");
  c.append(kicker("info", "pattern", label({ en: "From her", hi: "उनकी ओर से" }), a.created_label));
  c.append(el("h3", "", label({ en: a.title, hi: a.title_hi || a.title })));
  const body = label({ en: a.body, hi: a.body_hi || a.body });
  if (body) c.append(el("p", "", body));
  if (a.quote_lang === "hi" && a.quote_en) c.append(el("p", "cg-sub", a.quote_en));
  if (a.status === "open") c.append(actionRow(actionButton(label(COPY.handled), "quiet", a, "handled")));
  appendError(c, a);
  return c;
}

function patternCard(a) {
  const c = el("section", "cg-card compact");
  c.append(kicker("info", "pattern", label(COPY.kPattern), a.created_label));
  c.append(el("h3", "", a.title));
  if (a.body) c.append(el("p", "", a.body));
  // pattern_change says what approve does: "shift" moves the bedtime reminder (from -> to), "noted" only stores the wish.
  const change = a.pattern_change || { mode: "noted" };
  const shifts = change.mode === "shift" && change.from && change.to;
  if (a.status === "open") {
    const move = shifts ? fill(COPY.moveTo, { time: formatTime(change.to) }) : label(COPY.noteEarlier);
    const keep = shifts ? fill(COPY.keepAt, { time: formatTime(change.from) }) : label(COPY.keepAsIs);
    c.append(actionRow(actionButton(move, "info", a, "approve"), actionButton(keep, "quiet", a, "skip")));
  } else if (a.status === "approved") {
    c.append(el("span", "cg-note info", shifts ? fill(COPY.patternMoved, { time: formatTime(change.to) }) : label(COPY.patternNoted)));
  } else if (a.status === "skipped") {
    c.append(el("span", "cg-note info", label(COPY.patternKept)));
  }
  appendError(c, a);
  return c;
}

function cardFor(a) {
  if (a.type === "urgent") return urgentCard(a);
  if (a.type === "missed_meal") return mealCard(a);
  if (a.type === "refill") return refillCard(a);
  if (a.type === "missed_dose") return missedCard(a);
  if (a.type === "pattern") return patternCard(a);
  if (a.type === "profile_flag") return flagCard(a);
  if (a.type === "family_message") return messageCard(a);
  return null; // a type this screen does not show
}

function takenCard(rows) {
  const box = el("section", "cg-taken");
  for (const r of rows) {
    const row = el("div", "cg-taken-row");
    row.append(svg("check", 18, 2.2), el("span", "name", [r.medicine, r.strength].filter(Boolean).join(" ")), el("span", "time", label(COPY.taken) + " " + formatIsoTime(r.at)));
    box.append(row);
  }
  return box;
}

function headerBlock(h) {
  const top = el("div", "cg-alerts-top");
  top.append(el("span", "cg-brand", "nadi"), el("span", "cg-date", fmtDate(h.date)));
  const titleBox = el("div", "");
  titleBox.append(el("h1", "cg-alerts-title", h.patient_name || ""));
  if (h.medicine_count !== null && h.medicine_count !== undefined) titleBox.append(el("p", "cg-sub", fill(COPY.medicinesCount, { n: h.medicine_count })));
  const stats = el("div", "cg-stats");
  if (h.doses_taken !== null && h.doses_total !== null && h.doses_total !== undefined) {
    stats.append(statCell(label(COPY.dosesLabel), fill(COPY.dosesValue, { taken: h.doses_taken, total: h.doses_total }), false));
  }
  const n = Number(h.needs_count || 0);
  stats.append(statCell(label(COPY.needsLabel), n === 1 ? label(COPY.needsOne) : fill(COPY.needsMany, { n }), n > 0));
  return [top, titleBox, stats];
}

/** The open needs cards. */
function needsList() {
  const map = new Map();
  for (const a of state.data.needs_now || []) map.set(a.id, a);
  return [...map.values()];
}

function render() {
  const d = state.data;
  if (!d) return;
  mount(document.getElementById("cg-header"), headerBlock(d.header || {}));
  const children = [el("h2", "cg-h2", label(COPY.needsHead))];
  const needs = needsList().map(cardFor).filter(Boolean);
  if (needs.length) children.push(...needs);
  else children.push(el("p", "cg-state", label(COPY.empty)));

  const earlier = d.earlier_today || { alerts: [], taken: [] };
  children.push(el("h2", "cg-h2", label(COPY.earlierHead)));
  children.push(...(earlier.alerts || []).map(cardFor).filter(Boolean));
  if (earlier.taken && earlier.taken.length) children.push(takenCard(earlier.taken));
  if (d.hidden_by_consent) children.push(el("p", "cg-muted", label(COPY.hidden)));
  mount(document.getElementById("app"), children);
}

async function load() {
  const res = await fetchJson("/api/app/alerts-screen");
  if (!res.ok) return mount(document.getElementById("app"), errorState(res.error, load));
  state.data = res.data;
  render();
}

mountNav("alerts");
mount(document.getElementById("app"), loadingState());
load();
