import { fetchJson, el, mount, errorState, loadingState, mountBack, label, lang, button, formatIsoTime } from "./cg_common.js";

// Copy for this screen. Hindi is written here, never machine-translated at runtime. No Tamil in v1.
const S = {
  felt: { en: "How {name} said she felt", hi: "{name} ने बताया कि उन्हें कैसा लगा" },
  times: { en: "{n} times", hi: "{n} बार" },
  once: { en: "Once", hi: "एक बार" },
  lastOn: { en: "last on {date}", hi: "आखिरी बार {date}" },
  alerted: { en: "family was alerted", hi: "परिवार को सूचना दी गई" },
  noFeelings: { en: "Nothing was said in this period.", hi: "इस अवधि में कुछ नहीं कहा गया।" },
  meds: { en: "Medicines taken", hi: "ली गई दवाइयाँ" },
  of: { en: "{taken} of {total}", hi: "{total} में से {taken}" },
  missed: { en: "{n} missed", hi: "{n} छूटीं" },
  meals: { en: "Meals and activity", hi: "भोजन और गतिविधि" },
  missedMeals: { en: "Missed meals", hi: "छूटे हुए भोजन" },
  walked: { en: "Walked", hi: "टहलना" },
  walkDays: { en: "{days} of {of} days", hi: "{of} में से {days} दिन" },
  questions: { en: "Questions from the family", hi: "परिवार के सवाल" },
  noQuestions: { en: "No questions yet.", hi: "अभी कोई सवाल नहीं।" },
  askPlaceholder: { en: "Type a question for the doctor", hi: "डॉक्टर के लिए सवाल लिखें" },
  askLabel: { en: "Question for the doctor", hi: "डॉक्टर के लिए सवाल" },
  add: { en: "Add", hi: "जोड़ें" },
  remove: { en: "Delete", hi: "हटाएँ" },
  rx: { en: "Prescriptions", hi: "पर्चे" },
  noDoctor: { en: "Doctor not named", hi: "डॉक्टर का नाम दर्ज नहीं" },
  medCount: { en: "{n} medicines", hi: "{n} दवाइयाँ" },
  photo: { en: "photo on file", hi: "फ़ोटो सुरक्षित है" },
  replaced: { en: "replaced", hi: "बदल दिया गया" },
  reports: { en: "Doctor reports", hi: "डॉक्टर की रिपोर्ट" },
  comingLater: { en: "Coming later", hi: "जल्द आएगा" },
  reportsNote: { en: "Lab and scan reports will appear here. Not part of this version.", hi: "लैब और स्कैन रिपोर्ट यहाँ दिखेंगी। यह संस्करण में नहीं है।" },
  title: { en: "Doctor visit summary", hi: "डॉक्टर विज़िट सारांश" },
  subtitle: { en: "{name} · for {doctor}, {date} · last {days} days", hi: "{name} · {doctor} के लिए, {date} · पिछले {days} दिन" },
  subtitleNoDoctor: { en: "{name} · {date} · last {days} days", hi: "{name} · {date} · पिछले {days} दिन" },
  share: { en: "Share", hi: "साझा करें" },
  print: { en: "Print", hi: "प्रिंट" },
  copied: { en: "Summary copied to clipboard", hi: "सारांश क्लिपबोर्ड पर कॉपी हो गया" },
  shareFailed: { en: "Could not share. Try again.", hi: "साझा नहीं हो सका। फिर कोशिश करें।" },
  saveFailed: { en: "Could not save. Try again.", hi: "सहेजा नहीं जा सका। फिर कोशिश करें।" },
};
const MEAL = {
  breakfast: { en: "Breakfast", hi: "नाश्ता" },
  lunch: { en: "Lunch", hi: "दोपहर का खाना" },
  dinner: { en: "Dinner", hi: "रात का खाना" },
};
// Symptom labels the API groups feelings by (data/event_phrases.json feeling_labels); anything else shows as typed.
const FEELING = {
  knee_pain: { en: "Knee pain", hi: "घुटने में दर्द" },
  tired_morning: { en: "Tired in the morning", hi: "सुबह थकान" },
  tired: { en: "Tired", hi: "थकान" },
  chest_pain: { en: "Chest pain", hi: "सीने में दर्द" },
  dizzy: { en: "Dizzy", hi: "चक्कर आना" },
  weak: { en: "Weak", hi: "कमज़ोरी" },
  headache: { en: "Headache", hi: "सिर दर्द" },
  back_pain: { en: "Back pain", hi: "कमर दर्द" },
  good: { en: "Good", hi: "अच्छा" },
  unwell: { en: "Not feeling well", hi: "तबीयत ठीक नहीं" },
};
const MEAL_ORDER = ["breakfast", "lunch", "dinner"];

let summary = null;
let statusLine = null;

/** {en, hi} with {vars} filled in, in the current language. */
function say(map, vars = {}, language = lang()) {
  let s = label(map, language);
  for (const [k, v] of Object.entries(vars)) s = s.replace(`{${k}}`, String(v));
  return s;
}

function dayOf(value) {
  return /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(value + "T12:00:00+05:30") : new Date(value);
}

/** "11 Dec" (or with year / weekday) in IST, in the current language. */
function fmtDay(value, opts = {}) {
  const d = dayOf(value);
  if (!value || isNaN(d)) return "";
  return new Intl.DateTimeFormat(lang() === "hi" ? "hi-IN" : "en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", ...opts }).format(d);
}

function countText(n) {
  return n === 1 ? say(S.once) : say(S.times, { n });
}

/** A feeling's group key is its symptom label (else the old good/unwell value). */
function feelingLabel(f) {
  const key = typeof f === "string" ? f : f.label || f.kind;
  if (FEELING[key]) return label(FEELING[key]);
  return String(key || "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

function medicineName(m) {
  return [m.name, m.strength].filter(Boolean).join(" ");
}

function daysSpanned(since, until) {
  return Math.round((Date.parse(until + "T00:00:00Z") - Date.parse(since + "T00:00:00Z")) / 86400000) + 1;
}

/** A list row: left = [title, sub?] (sub may be null), right = value text. */
function row(title, sub, value) {
  const text = el("div", "vp-row-text", null);
  text.append(el("span", "vp-row-title", title));
  if (sub) text.append(el("span", "vp-row-sub", sub));
  const r = el("div", "vp-row");
  r.append(text, el("span", "vp-value", value));
  return r;
}

function card(...children) {
  const c = el("section", "cg-card vp-card");
  c.append(...children.filter(Boolean));
  return c;
}

function h2(text, right) {
  if (!right) return el("h2", "vp-h2", text);
  const wrap = el("div", "vp-h2-row");
  wrap.append(el("h2", "vp-h2", text), el("span", "vp-value", right));
  return wrap;
}

function feltCard(sec, name) {
  const feelings = sec.feelings || [];
  const urgent = sec.urgent || [];
  const children = [h2(say(S.felt, { name })), el("p", "vp-note", sec.disclaimer)];
  if (!feelings.length && !urgent.length) children.push(el("p", "vp-empty", say(S.noFeelings)));
  // A chest-pain feeling and its urgent alert are one event: show it once, with "family was alerted".
  const chestShown = urgent.length > 0 && feelings.some((f) => f.label === "chest_pain");
  for (const f of feelings) {
    const quote = f.last_quote ? `"${f.last_quote}"` : null;
    const alerted = chestShown && f.label === "chest_pain";
    const lastOn = alerted ? `${fmtDay(f.last_at)}, ${formatIsoTime(f.last_at)} · ${say(S.alerted)}` : say(S.lastOn, { date: fmtDay(f.last_at) });
    children.push(row(feelingLabel(f), [quote, lastOn].filter(Boolean).join(" · "), countText(f.count)));
  }
  for (const u of chestShown ? [] : urgent) {
    const when = `${fmtDay(u.at)}, ${formatIsoTime(u.at)} · ${say(S.alerted)}`;
    children.push(row(u.quote_en || u.quote || "", when, countText(u.count || 1)));
  }
  return card(...children);
}

function medicinesCard(sec) {
  const meds = sec.medicines || [];
  const taken = meds.reduce((n, m) => n + m.taken, 0);
  const total = meds.reduce((n, m) => n + m.expected, 0);
  const children = [h2(say(S.meds), total ? say(S.of, { taken, total }) : null)];
  for (const m of meds) {
    const sub = m.missed > 0 ? say(S.missed, { n: m.missed }) : null;
    children.push(row(medicineName(m), sub, say(S.of, { taken: m.taken, total: m.expected })));
  }
  return card(...children);
}

function mealsCard(sec) {
  const missed = sec.missed_meals || { total: 0, by_meal: {} };
  const walks = sec.walks || { days: 0, of_days: 0 };
  const byMeal = MEAL_ORDER.filter((k) => missed.by_meal && missed.by_meal[k])
    .map((k) => `${label(MEAL[k])} ${missed.by_meal[k]}`).join(" · ");
  return card(
    h2(say(S.meals)),
    row(say(S.missedMeals), byMeal || null, String(missed.total)),
    row(say(S.walked), null, say(S.walkDays, { days: walks.days, of: walks.of_days })),
  );
}

function questionsCard(sec, onChange) {
  const questions = sec.questions || [];
  const children = [h2(say(S.questions))];
  const errorBox = el("p", "vp-error", null, { role: "alert" });
  if (!questions.length) children.push(el("p", "vp-empty", say(S.noQuestions)));
  const list = el("ol", "vp-questions", null);
  for (const q of questions) {
    const item = el("li", "vp-question", null);
    const remove = button(say(S.remove), async () => {
      remove.disabled = true;
      const res = await fetchJson(`/api/visit-summary/questions/${encodeURIComponent(q.id)}`, { method: "DELETE" });
      if (!res.ok) { remove.disabled = false; return showError(errorBox, res.error || say(S.saveFailed)); }
      onChange();
    }, "secondary");
    remove.setAttribute("aria-label", `${say(S.remove)}: ${q.text}`);
    item.append(el("p", "", q.text), remove);
    list.append(item);
  }
  if (questions.length) children.push(list);

  const input = el("input", "vp-input", null, { type: "text", maxlength: "300", placeholder: say(S.askPlaceholder), "aria-label": say(S.askLabel) });
  const form = el("form", "vp-form", null);
  const add = el("button", "cg-btn", say(S.add), { type: "submit" });
  form.append(input, add);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    add.disabled = true;
    const res = await fetchJson("/api/visit-summary/questions", { method: "POST", body: { text } });
    add.disabled = false;
    if (!res.ok) return showError(errorBox, res.error || say(S.saveFailed));
    onChange();
  });
  return card(...children, form, errorBox);
}

function showError(node, message) {
  node.textContent = message;
}

function prescriptionsCard(sec) {
  const list = sec.prescriptions || [];
  const children = [h2(say(S.rx))];
  for (const rx of list) {
    const parts = [say(S.medCount, { n: rx.medicine_count })];
    if (rx.status === "superseded") parts.push(say(S.replaced));
    if (rx.photo_on_file) parts.push(say(S.photo));
    children.push(row(rx.doctor || say(S.noDoctor), parts.join(" · "), fmtDay(rx.date, { year: "numeric" })));
  }
  return card(...children);
}

function reportsPlaceholder() {
  const box = el("section", "vp-later", null);
  const top = el("div", "vp-h2-row", null);
  top.append(el("h2", "vp-h2", say(S.reports)), el("span", "vp-later-badge", say(S.comingLater)));
  box.append(top, el("p", "vp-later-text", say(S.reportsNote)));
  return box;
}

function sectionByKey(s, key) {
  return (s.sections || []).find((x) => x.key === key) || {};
}

/** Plain-text version of the summary for Share and the clipboard. */
function summaryText(s) {
  const out = [];
  const doctor = s.doctor;
  const days = daysSpanned(s.since, s.until);
  out.push(say(S.title));
  out.push(say(doctor ? S.subtitle : S.subtitleNoDoctor, { name: s.patient_name, doctor, date: fmtDay(s.until, { weekday: "short" }), days }));
  const felt = sectionByKey(s, "felt");
  out.push("", say(S.felt, { name: s.patient_name }), felt.disclaimer || "");
  for (const f of felt.feelings || []) out.push(`- ${feelingLabel(f)}: ${countText(f.count)} (${say(S.lastOn, { date: fmtDay(f.last_at) })})`);
  for (const u of felt.urgent || []) out.push(`- ${u.quote_en || u.quote || ""}: ${fmtDay(u.at)}, ${formatIsoTime(u.at)} · ${say(S.alerted)}`);
  const meds = sectionByKey(s, "medicines_taken").medicines || [];
  const taken = meds.reduce((n, m) => n + m.taken, 0);
  const total = meds.reduce((n, m) => n + m.expected, 0);
  out.push("", `${say(S.meds)}${total ? ": " + say(S.of, { taken, total }) : ""}`);
  for (const m of meds) out.push(`- ${medicineName(m)}: ${say(S.of, { taken: m.taken, total: m.expected })}`);
  const meals = sectionByKey(s, "meals_activity");
  const walks = meals.walks || { days: 0, of_days: 0 };
  out.push("", say(S.meals), `- ${say(S.missedMeals)}: ${(meals.missed_meals || {}).total || 0}`, `- ${say(S.walked)}: ${say(S.walkDays, { days: walks.days, of: walks.of_days })}`);
  const questions = sectionByKey(s, "family_questions").questions || [];
  out.push("", say(S.questions));
  questions.forEach((q, i) => out.push(`${i + 1}. ${q.text}`));
  const rx = sectionByKey(s, "prescriptions").prescriptions || [];
  out.push("", say(S.rx));
  for (const r of rx) out.push(`- ${r.doctor || say(S.noDoctor)}: ${say(S.medCount, { n: r.medicine_count })}, ${fmtDay(r.date, { year: "numeric" })}`);
  out.push("", `${say(S.reports)}: ${say(S.comingLater)}`);
  return out.join("\n");
}

function renderHead(s) {
  const head = document.getElementById("vp-head");
  if (!head) return;
  const days = daysSpanned(s.since, s.until);
  const subtitle = say(s.doctor ? S.subtitle : S.subtitleNoDoctor, {
    name: s.patient_name, doctor: s.doctor, date: fmtDay(s.until, { weekday: "short" }), days,
  });
  const share = button(say(S.share), shareSummary);
  const print = button(say(S.print), () => window.print(), "secondary vp-print");
  const actions = el("div", "vp-actions", null);
  actions.append(share, print);
  statusLine = el("p", "vp-status", "", { role: "status" });
  mount(head, el("h1", "vp-title", say(S.title)), el("p", "vp-sub", subtitle), actions, statusLine);
}

async function shareSummary() {
  if (!summary) return;
  const text = summaryText(summary);
  if (navigator.share) {
    try { await navigator.share({ title: say(S.title), text }); } catch { /* cancelled */ }
    return;
  }
  try {
    await navigator.clipboard.writeText(text);
    if (statusLine) statusLine.textContent = say(S.copied);
  } catch {
    if (statusLine) statusLine.textContent = say(S.shareFailed);
  }
}

function renderBody(s) {
  const app = document.getElementById("app");
  const felt = sectionByKey(s, "felt");
  mount(app,
    feltCard(felt, s.patient_name),
    medicinesCard(sectionByKey(s, "medicines_taken")),
    mealsCard(sectionByKey(s, "meals_activity")),
    questionsCard(sectionByKey(s, "family_questions"), load),
    prescriptionsCard(sectionByKey(s, "prescriptions")),
    reportsPlaceholder(),
  );
}

async function load() {
  const app = document.getElementById("app");
  mount(app, loadingState());
  const res = await fetchJson("/api/visit-summary");
  if (!res.ok) return mount(app, errorState(res.error, load));
  summary = res.data;
  renderHead(summary);
  renderBody(summary);
}

mountBack();
load();
