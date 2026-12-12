// Caregiver setup: shell, shared state (ctx), progress header and the shared form controls.
// Built with createElement / textContent / setAttribute only. Never innerHTML.
import { el, mount, fetchJson, loadingState, button } from "./cg_common.js";

const NS = (window.NadiSetup = window.NadiSetup || {});

const STEP_COUNT = 4;
const SAVE_ON_NEXT = new Set([1, 4]); // Next from step 1 and 4 saves the profile (step 4 saves before the welcome call)

const DEFAULT_PROFILE = {
  patient: { name: "", nickname: "", phone: "", phone_type: "basic", language: "en" },
  call_windows: ["morning", "lunch", "night"],
  quiet: { enabled: false, from: "22:00", to: "07:00" },
  contacts: [],
  health: { allergies: [], conditions: [], diet: [], doctor: { name: "", phone: "" } },
  meals: { breakfast: "08:00", lunch: "13:30", dinner: "20:30", bedtime: "22:00" },
  rules: {
    reminders: true, meals: true, walk_water: true, feeling: true,
    missed_dose_retry: true, urgent_words: true,
    order_mode: "ask", budget: null, pharmacy: "",
  },
};

const STEP_COPY = {
  1: {
    title: (p) => (p.patient.nickname || "").trim() ? `Tell us about ${p.patient.nickname.trim()}` : "Tell us about her",
    sub: "Nadi will call her for medicines, meals and how she feels. She doesn't need an app.",
  },
  2: { title: () => "Add her prescription", sub: "Take a photo. Nadi reads it, then you check every medicine." },
  3: { title: () => "Check each medicine", sub: "Tap anything that looks wrong. Nothing is final until you save." },
  4: { title: () => "What should Nadi do?", sub: "You can change all of this later." },
};

const isPlain = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const clone = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));

/** Deep merge: plain objects merge key by key, arrays and scalars are replaced. */
function merge(base, over) {
  if (over === undefined) return clone(base);
  if (isPlain(base) && isPlain(over)) {
    const out = {};
    for (const k of new Set([...Object.keys(base), ...Object.keys(over)])) out[k] = merge(base[k], over[k]);
    return out;
  }
  return clone(over);
}

const state = { step: 1, profile: clone(DEFAULT_PROFILE), busy: false };
let stepSlot = null;
let headerSlot = null;
let stepError = null;

const api = {
  async getProfile() {
    return fetchJson("/api/setup/profile");
  },
  async saveProfile(profile) {
    return fetchJson("/api/setup/profile", { method: "PUT", body: profile });
  },
  async welcomeCall() {
    return fetchJson("/api/setup/welcome-call", { method: "POST" });
  },
};

function moduleFor(step) {
  const m = NS["step" + step];
  return m && typeof m.mount === "function" ? m : null;
}

function renderHeader() {
  if (!headerSlot) return;
  const copy = STEP_COPY[state.step];
  const bars = [];
  for (let i = 1; i <= STEP_COUNT; i++) bars.push(el("span", "setup-bar" + (i <= state.step ? " on" : "")));
  const top = el("div", "setup-top");
  top.append(el("span", "cg-brand", "nadi"), el("span", "setup-count", `Step ${state.step} of ${STEP_COUNT}`));
  headerSlot.replaceChildren(
    top,
    el("div", "setup-progress", null, { "aria-hidden": "true" }),
    el("h1", "cg-title", copy.title(state.profile)),
    el("p", "cg-sub", copy.sub),
  );
  headerSlot.querySelector(".setup-progress").append(...bars);
}

function unavailableCard() {
  const card = el("section", "cg-card setup-card");
  card.append(el("h2", "setup-h2", "This step is not available yet"));
  card.append(el("p", "setup-note", "Nadi will ask this in a later update. You can carry on to the next step."));
  const row = el("div", "setup-actions");
  if (state.step > 1) row.append(button("Back", () => goBack(), "secondary"));
  if (state.step < STEP_COUNT) row.append(button("Next", () => goNext()));
  card.append(row);
  return card;
}

function mountStep() {
  if (!stepSlot) return;
  const wrap = el("div", "setup-step");
  stepError = el("p", "setup-form-error", null, { role: "alert" });
  stepSlot.replaceChildren(wrap, stepError);
  const mod = moduleFor(state.step);
  if (!mod) {
    wrap.append(unavailableCard());
    return;
  }
  try {
    mod.mount(wrap, ctx);
  } catch {
    wrap.replaceChildren(unavailableCard());
  }
}

function go(step) {
  state.step = Math.min(Math.max(step, 1), STEP_COUNT);
  renderHeader();
  mountStep();
  window.scrollTo(0, 0);
}

function goBack() {
  if (state.step > 1) go(state.step - 1);
}

async function save() {
  const res = await api.saveProfile(state.profile);
  return res.ok;
}

async function goNext() {
  if (state.busy) return false;
  const mod = moduleFor(state.step);
  if (mod && typeof mod.validate === "function" && mod.validate() === false) return false;
  if (SAVE_ON_NEXT.has(state.step)) {
    state.busy = true;
    if (stepError) stepError.textContent = "";
    const ok = await save();
    state.busy = false;
    if (!ok) {
      if (stepError) stepError.textContent = "Could not save. Check your connection and try again.";
      return false;
    }
  }
  if (state.step < STEP_COUNT) go(state.step + 1);
  return true;
}

/** Shared state handed to every step module: mount(container, ctx) and validate(). */
const ctx = {
  get profile() { return state.profile; },
  setProfile(patch) {
    state.profile = merge(state.profile, patch);
    return state.profile;
  },
  refreshHeader: renderHeader,
  goNext,
  goBack,
  save,
  api,
};

// ---------- shared form controls (exported on window.NadiSetup.util for the step modules) ----------

let idSeq = 0;
const nextId = () => `setup-f-${++idSeq}`;

const isBlank = (v) => !String(v || "").trim();

/** Phone-shaped: 10 to 13 digits, optional leading +, spaces, dashes and brackets. */
function isPhone(v) {
  const s = String(v || "").trim();
  if (!/^\+?[\d\s()-]+$/.test(s)) return false;
  const digits = s.replace(/\D/g, "");
  return digits.length >= 10 && digits.length <= 13;
}

const svgNS = "http://www.w3.org/2000/svg";
function svg(paths, size = 16) {
  const node = document.createElementNS(svgNS, "svg");
  for (const [k, v] of Object.entries({ width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) node.setAttribute(k, String(v));
  for (const d of paths) {
    const p = document.createElementNS(svgNS, "path");
    p.setAttribute("d", d);
    node.append(p);
  }
  return node;
}

/** Labelled text input with an inline error line. Errors show after the field is left, or when the step is submitted. Typing is never blocked. */
function textField({ label, value = "", placeholder = "", type = "text", inputMode, autocomplete, validate, onChange }) {
  const id = nextId();
  const errId = id + "-err";
  const input = el("input", "setup-input", null, { id, name: id, type, placeholder });
  if (inputMode) input.setAttribute("inputmode", inputMode);
  if (autocomplete) input.setAttribute("autocomplete", autocomplete);
  input.value = value || "";
  const err = el("div", "setup-error", "", { id: errId });
  let touched = false;
  const check = () => {
    const msg = validate ? validate(input.value) || "" : "";
    err.textContent = msg;
    input.setAttribute("aria-invalid", msg ? "true" : "false");
    if (msg) input.setAttribute("aria-describedby", errId);
    else input.removeAttribute("aria-describedby");
    return !msg;
  };
  input.addEventListener("input", () => {
    if (onChange) onChange(input.value);
    if (touched) check();
  });
  input.addEventListener("blur", () => {
    touched = true;
    check();
  });
  const wrap = el("div", "setup-field");
  wrap.append(el("label", "setup-label", label, { for: id }), input, err);
  return { wrap, input, check };
}

/** Labelled time input (HH:MM, 24h). */
function timeField({ label, value, onChange }) {
  const id = nextId();
  const input = el("input", "setup-input setup-time", null, { id, name: id, type: "time" });
  input.value = value || "";
  input.addEventListener("change", () => onChange && onChange(input.value));
  const wrap = el("div", "setup-field");
  wrap.append(el("label", "setup-label", label, { for: id }), input);
  return wrap;
}

/** Multi-select chips (aria-pressed). options: [{value, label}]. */
function toggleChips({ options, selected, onChange }) {
  let current = [...selected];
  const box = el("div", "setup-chips");
  const render = () => {
    box.replaceChildren(...options.map((o) => {
      const on = current.includes(o.value);
      const b = el("button", "setup-chip" + (on ? " on" : ""), o.label, { type: "button", "aria-pressed": on ? "true" : "false" });
      b.addEventListener("click", () => {
        current = on ? current.filter((x) => x !== o.value) : [...current, o.value];
        onChange && onChange([...current]);
        render();
      });
      return b;
    }));
  };
  render();
  return box;
}

/** Single-select segmented chips. options: [{value, label}]. */
function segmented({ options, value, onChange }) {
  let current = value;
  const box = el("div", "setup-chips", null, { role: "group" });
  const render = () => {
    box.replaceChildren(...options.map((o) => {
      const on = current === o.value;
      const b = el("button", "setup-chip" + (on ? " on" : ""), o.label, { type: "button", "aria-pressed": on ? "true" : "false" });
      b.addEventListener("click", () => {
        if (current === o.value) return;
        current = o.value;
        onChange && onChange(current);
        render();
      });
      return b;
    }));
  };
  render();
  return box;
}

/**
 * Chip list with quick picks and free text. quick: preset chips (toggle on/off).
 * Free-text entries show as removable chips. Enter or Add adds the entry.
 */
function chipEditor({ values, quick = [], placeholder = "", addLabel = "Add", hint = "", onChange }) {
  let current = [...values];
  let draft = "";
  const root = el("div", "setup-chipbox");
  const commit = (refocus) => {
    onChange && onChange([...current]);
    render(refocus);
  };
  const add = () => {
    const v = draft.trim().slice(0, 40);
    draft = "";
    if (!v) return commit(true);
    if (!current.some((x) => x.toLowerCase() === v.toLowerCase())) current = [...current, v];
    commit(true);
  };
  const render = (refocus) => {
    const parts = [];
    if (quick.length) {
      parts.push(el("div", "setup-chips", null, null));
      parts[parts.length - 1].replaceChildren(...quick.map((q) => {
        const on = current.includes(q);
        const b = el("button", "setup-chip" + (on ? " on" : ""), q, { type: "button", "aria-pressed": on ? "true" : "false" });
        b.addEventListener("click", () => {
          current = on ? current.filter((x) => x !== q) : [...current, q];
          commit(false);
        });
        return b;
      }));
    }
    const custom = current.filter((v) => !quick.includes(v));
    if (custom.length) {
      const row = el("div", "setup-chips");
      row.replaceChildren(...custom.map((c) => {
        const b = el("button", "setup-chip on setup-chip-remove", null, { type: "button", "aria-label": `Remove ${c}` });
        b.append(document.createTextNode(c), el("span", "setup-x", "×", { "aria-hidden": "true" }));
        b.addEventListener("click", () => {
          current = current.filter((x) => x !== c);
          commit(true);
        });
        return b;
      }));
      parts.push(row);
    }
    const input = el("input", "setup-input setup-chip-input", null, { type: "text", placeholder, "aria-label": placeholder || addLabel, maxlength: "40" });
    input.value = draft;
    input.addEventListener("input", () => { draft = input.value; });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        add();
      }
    });
    const addBtn = button(addLabel, add, "secondary setup-add");
    const entry = el("div", "setup-entry");
    entry.append(input, addBtn);
    parts.push(entry);
    if (hint) parts.push(el("div", "setup-hint", hint));
    root.replaceChildren(...parts);
    if (refocus) input.focus();
  };
  render(false);
  return root;
}

/** A row with a title, a description and a real switch (role="switch"). */
function switchRow({ title, desc, checked, onChange }) {
  const id = nextId();
  const row = el("div", "setup-switch-row");
  const text = el("div", "setup-switch-text");
  text.append(el("div", "setup-switch-title", title, { id }));
  if (desc) text.append(el("div", "setup-switch-desc", desc));
  const sw = el("button", "setup-switch" + (checked ? " on" : ""), null, { type: "button", role: "switch", "aria-checked": checked ? "true" : "false", "aria-labelledby": id });
  sw.append(el("span", "setup-track", null, { "aria-hidden": "true" }));
  sw.addEventListener("click", () => {
    const next = sw.getAttribute("aria-checked") !== "true";
    sw.setAttribute("aria-checked", next ? "true" : "false");
    sw.classList.toggle("on", next);
    onChange && onChange(next);
  });
  row.append(text, sw);
  return row;
}

NS.util = { el, mount, button, svg, isBlank, isPhone, textField, timeField, toggleChips, segmented, chipEditor, switchRow };

// ---------- boot ----------

/**
 * Mount the 4-step setup. On setup.html it uses #setup-header and #step.
 * The legacy shell (app.js) calls mountSetup(element) and gets the same flow built inside that element.
 */
export async function mountSetup(container) {
  if (container) {
    const header = el("header", "cg-header setup-header");
    const main = el("main", "cg-main setup-main");
    container.replaceChildren(header, main);
    headerSlot = header;
    stepSlot = main;
  } else {
    headerSlot = document.getElementById("setup-header");
    stepSlot = document.getElementById("step");
  }
  if (stepSlot) mount(stepSlot, loadingState());
  try {
    const res = await api.getProfile();
    if (res.ok && isPlain(res.data)) state.profile = merge(DEFAULT_PROFILE, res.data);
  } catch {
    // Start from the defaults; the form still works.
  }
  go(1);
}

document.addEventListener("DOMContentLoaded", () => {
  if (document.getElementById("setup-header")) mountSetup();
});
