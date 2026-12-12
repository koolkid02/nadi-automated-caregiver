// Shared helpers for the caregiver app screens. Server strings go in with textContent only, never innerHTML.

const ICONS = {
  alerts: ["M6 16V11a6 6 0 0 1 12 0v5l2 2H4z", "M10 20a2 2 0 0 0 4 0"],
  medicines: ["M4.5 12.5l8-8a4.95 4.95 0 0 1 7 7l-8 8a4.95 4.95 0 0 1-7-7z", "M8.5 8.5l7 7"],
  activity: ["M3 12h4l3-8 4 16 3-8h4"],
};
const TABS = [
  ["alerts", "/", { en: "Alerts", hi: "अलर्ट" }],
  ["medicines", "/medicines", { en: "Medicines", hi: "दवाइयाँ" }],
  ["activity", "/activity", { en: "Activity", hi: "गतिविधि" }],
];
const WORDS = {
  today: { en: "Today", hi: "आज" }, yesterday: { en: "Yesterday", hi: "कल" },
  daysAgo: { en: "{n} days ago", hi: "{n} दिन पहले" }, tomorrow: { en: "Tomorrow", hi: "कल" },
  loading: { en: "Loading...", hi: "लोड हो रहा है..." },
  error: { en: "Could not load this. Try again.", hi: "यह लोड नहीं हो सका। फिर कोशिश करें।" },
  retry: { en: "Try again", hi: "फिर कोशिश करें" },
  back: { en: "Back to Activity", hi: "गतिविधि पर वापस" },
};

export function lang() {
  return localStorage.getItem("cg_lang") === "hi" ? "hi" : "en";
}

/** Pick the English or Hindi text from {en, hi}; falls back to English. Hindi is never invented here. */
export function label(map, language = lang()) {
  if (typeof map === "string") return map;
  return (map && (map[language] || map.en)) || "";
}

/** t("today") from the shared word list. */
export function t(key, language = lang(), vars = {}) {
  let s = label(WORDS[key] || { en: key }, language);
  for (const [k, v] of Object.entries(vars)) s = s.replace(`{${k}}`, String(v));
  return s;
}

/** fetch JSON. Resolves {ok, status, data, error}; never throws. error is a plain string for the screen. */
export async function fetchJson(url, options = {}) {
  try {
    const init = { ...options };
    if (init.body && typeof init.body !== "string") {
      init.body = JSON.stringify(init.body);
      init.headers = { "Content-Type": "application/json", ...(init.headers || {}) };
    }
    const res = await fetch(url, init);
    let data = null;
    try { data = await res.json(); } catch { /* no body */ }
    if (!res.ok) return { ok: false, status: res.status, data, error: (data && data.detail && String(data.detail)) || t("error") };
    return { ok: true, status: res.status, data, error: null };
  } catch {
    return { ok: false, status: 0, data: null, error: t("error") };
  }
}

/** el("div", "cg-card", "text", {attr: "v"}) with textContent only. Children can be appended with .append(). */
export function el(tag, className, text, attrs) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (attrs) for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

/** Replace a container's children (no innerHTML). */
export function mount(container, ...children) {
  container.replaceChildren(...children.flat().filter(Boolean));
  return container;
}

export function badge(text, kind = "") {
  return el("span", "cg-badge" + (kind ? " " + kind : ""), text);
}

export function button(text, onClick, kind = "") {
  const b = el("button", "cg-btn" + (kind ? " " + kind : ""), text, { type: "button" });
  if (onClick) b.addEventListener("click", onClick);
  return b;
}

export function loadingState(language = lang()) { return el("p", "cg-state", t("loading", language)); }

export function errorState(message, onRetry, language = lang()) {
  const box = el("div", "cg-state error");
  box.append(el("p", "", message || t("error", language)));
  if (onRetry) box.append(button(t("retry", language), onRetry, "secondary"));
  return box;
}

/** "08:05" (24h IST) -> "8:05 AM". Anything that is not HH:MM comes back unchanged. */
export function formatTime(hhmm) {
  const m = /^(\d{1,2}):(\d{2})/.exec(hhmm || "");
  if (!m) return hhmm || "";
  const h = Number(m[1]);
  return `${h % 12 || 12}:${m[2]} ${h < 12 ? "AM" : "PM"}`;
}

/** An ISO timestamp (UTC or offset) -> "HH:MM" in IST. */
export function istHHMM(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return "";
  return new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false }).format(d);
}

/** An ISO timestamp -> "8:05 AM" in IST. */
export function formatIsoTime(iso) { return formatTime(istHHMM(iso)); }

function istDay(d) {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(d); // YYYY-MM-DD
}

/** "Today", "Yesterday", "3 days ago", else "11 Dec". Accepts an ISO timestamp or YYYY-MM-DD. */
export function relativeDay(value, language = lang(), now = new Date()) {
  const d = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(value + "T12:00:00+05:30") : new Date(value);
  if (isNaN(d)) return "";
  const diff = Math.round((Date.parse(istDay(now) + "T00:00:00Z") - Date.parse(istDay(d) + "T00:00:00Z")) / 86400000);
  if (diff === 0) return t("today", language);
  if (diff === 1) return t("yesterday", language);
  if (diff === -1) return t("tomorrow", language);
  if (diff > 1 && diff < 7) return t("daysAgo", language, { n: diff });
  return new Intl.DateTimeFormat(language === "hi" ? "hi-IN" : "en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short" }).format(d);
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  for (const [k, v] of Object.entries({ width: 22, height: 22, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) svg.setAttribute(k, v);
  for (const d of ICONS[name]) {
    const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
    p.setAttribute("d", d);
    svg.append(p);
  }
  return svg;
}

/** Fill #cg-nav with the sticky 3-tab bar. active is "alerts", "medicines" or "activity" (visit prep passes "activity"-less: use mountBack). */
export function mountNav(active, language = lang()) {
  const nav = document.getElementById("cg-nav");
  if (!nav) return;
  nav.className = "cg-nav";
  nav.setAttribute("aria-label", "Main");
  nav.replaceChildren(...TABS.map(([key, href, names]) => {
    const a = el("a", "", null, { href });
    a.append(icon(key), document.createTextNode(label(names, language)));
    if (key === active) a.setAttribute("aria-current", "page");
    return a;
  }));
}

/** Visit prep: a back link to Activity in #cg-nav's place and in #cg-back; no tab bar. */
export function mountBack(language = lang()) {
  const slot = document.getElementById("cg-back");
  if (slot) mount(slot, el("a", "cg-back", "‹ " + t("back", language), { href: "/activity" }));
}
