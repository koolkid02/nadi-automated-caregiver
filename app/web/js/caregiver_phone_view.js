// The three screens of the caregiver phone (idle, ring, connected). Every string is untrusted: textContent only.
import { el } from "./cg_common.js";

export function fill(template, slots) {
  return String(template || "").replace(/\{(\w+)\}/g, (_, name) => (slots && name in slots ? slots[name] : "{" + name + "}"));
}

function clockParts(offsetMs, lang) {
  const now = new Date(Date.now() + offsetMs);
  const time = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "numeric", minute: "2-digit", hour12: true }).format(now).replace(/\s?[ap]m/i, "");
  const date = new Intl.DateTimeFormat(lang === "hi" ? "hi-IN" : "en-IN", { timeZone: "Asia/Kolkata", weekday: "short", day: "numeric", month: "short" }).format(now);
  return { time, date };
}

export function renderIdle(screen, state, note, offsetMs) {
  const parts = clockParts(offsetMs, state.lang);
  const top = el("div", "cp-top");
  top.append(el("div", "cp-date", parts.date), el("div", "cp-clock", parts.time));
  screen.replaceChildren(top, el("p", "cp-idle", note || state.words.cg_idle, { role: "status", "aria-live": "polite" }), el("p", "cp-foot", "Nadi - " + state.words.cg_title));
}

function quoteBlock(state) {
  const box = document.createDocumentFragment();
  const e = state.emergency;
  if (e.quote) {
    box.append(el("p", "cp-quote", "“" + e.quote + "”"));
    if (e.quote_en && e.quote_en !== e.quote) box.append(el("p", "cp-quote-en", e.quote_en));
  }
  return box;
}

export function renderRing(screen, state, actions) {
  const { words, emergency, call } = state;
  const card = el("div", "cp-ringcard", null, { role: "dialog", "aria-label": words.cg_urgent });
  const decline = el("button", "cp-round cp-round--decline", "✕", { type: "button", "aria-label": words.cg_decline });
  const accept = el("button", "cp-round cp-round--accept", "☎", { type: "button", "aria-label": words.cg_accept });
  decline.addEventListener("click", () => actions.decline(call));
  accept.addEventListener("click", () => actions.answer(call));
  const dWrap = el("div", "cp-action");
  dWrap.append(decline, el("span", "", words.cg_decline));
  const aWrap = el("div", "cp-action");
  aWrap.append(accept, el("span", "", words.cg_accept));
  const row = el("div", "cp-actions");
  row.append(dWrap, aWrap);
  card.append(
    el("p", "cp-kicker", words.cg_urgent),
    el("div", "cp-avatar", "N", { "aria-hidden": "true" }),
    el("h1", "cp-said", fill(words.cg_said, { nickname: emergency.patient_nickname })),
    quoteBlock(state),
    el("p", "cp-who cp-countdown", ""),
    row,
  );
  screen.replaceChildren(card);
  tickCountdown(screen, state, 0);
  accept.focus();
}

export function tickCountdown(screen, state, offsetMs) {
  const node = screen.querySelector(".cp-countdown");
  if (!node || !state.call) return;
  const elapsed = Math.max(0, Math.floor((Date.now() - (state.fetchedAt || Date.now())) / 1000));
  const left = Math.max(0, state.call.ring_seconds_left - elapsed);
  node.textContent = fill(state.words.cg_calling_as, { name: state.call.contact_name }) + " - " + left + "s";
}

function mmss(seconds) {
  const s = Math.max(0, seconds);
  return String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
}

export function tickTimer(screen, state, offsetMs) {
  const node = screen.querySelector(".cp-timer");
  if (!node || !state.call || !state.call.answered_at) return;
  const seconds = Math.floor((Date.now() + offsetMs - Date.parse(state.call.answered_at)) / 1000);
  node.textContent = mmss(seconds) + " - " + fill(state.words.cg_connected_to, { nickname: state.emergency.patient_nickname });
}

export function renderConnected(screen, state, actions, offsetMs) {
  const { words, emergency, call } = state;
  const body = el("div", "cp-conn");
  const words108 = el("a", "cp-btn cp-btn--108", words.cg_call108, { href: "tel:108" });
  const note = el("p", "cp-note", words.cg_cant_note);
  note.hidden = true;
  const ok = el("button", "cp-btn cp-btn--ok", words.cg_with_her, { type: "button" });
  const cant = el("button", "cp-btn cp-btn--ghost", words.cg_cant_reach, { type: "button" });
  ok.addEventListener("click", () => actions.acknowledge(emergency));
  cant.addEventListener("click", () => {
    note.hidden = false;
    cant.hidden = true;
  });
  const hang = el("button", "cp-btn cp-btn--ghost", words.cg_hang_up, { type: "button" });
  hang.addEventListener("click", () => actions.hangup(call));
  const btns = el("div", "cp-btns");
  btns.append(ok, words108, cant, hang);
  const said = el("div", "cp-words");
  said.append(el("strong", "", fill(words.cg_said, { nickname: emergency.patient_nickname }) + " "), document.createTextNode(emergency.quote || ""));
  body.append(
    el("h2", "", words.cg_connected),
    el("div", "cp-timer", ""),
    said,
    el("div", "cp-banner", words.cg_sim_banner, { role: "note" }),
    note,
    btns,
  );
  screen.replaceChildren(body);
  tickTimer(screen, state, offsetMs);
}
