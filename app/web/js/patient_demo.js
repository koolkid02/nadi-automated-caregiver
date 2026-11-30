// The patient page's Demo menu (plan 03.1-02, D-08): collapsed by default, labelled as not part of the product.
// Next slot moves the app clock, Reset needs two taps, and three links lead to the caregiver pages.
// DOM only through createElement and textContent. Standalone: it shares nothing with the caregiver pages' header script.
import { onEvent } from "./sse.js";

const TOAST_MS = 6000;
const CONFIRM_MS = 4000;
const NOTE = "For judges: these controls move the app clock to show the reminders. They are not part of the product.";
const FAILED = "Could not do that. Try again.";
const LINKS = [
  ["Caregiver setup", "/setup"],
  ["Dashboard", "/dashboard"],
  ["Old phone page", "/phone"],
];

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}

function showToast(lines) {
  for (const old of document.querySelectorAll(".pa-toast")) old.remove();
  const toast = node("div", "pa-toast", lines.filter(Boolean).join(" — "));
  toast.setAttribute("role", "status");
  document.body.append(toast);
  setTimeout(() => toast.remove(), TOAST_MS);
}

async function post(url) {
  const res = await fetch(url, { method: "POST" });
  if (!res.ok) throw new Error(url + " " + res.status);
  return res.json();
}

export function mountDemoMenu(headerEl, { onChange } = {}) {
  const toggle = node("button", "pa-demo-toggle", "Demo");
  toggle.type = "button";
  toggle.setAttribute("aria-expanded", "false");
  toggle.setAttribute("aria-controls", "pa-demo");

  const panel = node("div", "pa-demo-panel");
  panel.id = "pa-demo";
  panel.setAttribute("role", "region");
  panel.setAttribute("aria-label", "Demo controls");
  panel.hidden = true; // collapsed by default

  const note = node("p", "pa-demo-note", NOTE);
  const mode = node("p", "pa-demo-line", "");
  const clock = node("p", "pa-demo-line", "");

  const next = node("button", "pa-demo-btn", "Next slot");
  next.type = "button";
  const reset = node("button", "pa-demo-btn", "Reset demo");
  reset.type = "button";
  const links = node("div", "pa-demo-links");
  for (const [label, href] of LINKS) {
    const a = node("a", "pa-demo-link", label);
    a.href = href;
    links.append(a);
  }
  panel.append(note, mode, clock, next, reset, links);
  headerEl.append(toggle, panel);

  toggle.addEventListener("click", () => {
    panel.hidden = !panel.hidden;
    toggle.setAttribute("aria-expanded", panel.hidden ? "false" : "true");
  });

  function showClock(c) {
    if (!c) return;
    let text = "Clock: " + c.now_label;
    if (c.offset_seconds && c.offset_label) text += " (" + c.offset_label + ")";
    clock.textContent = text;
  }

  async function loadClock() {
    try {
      const res = await fetch("/api/clock");
      if (res.ok) showClock(await res.json());
    } catch (err) {
      console.error(err);
    }
  }

  async function loadMode() {
    try {
      const res = await fetch("/api/capabilities");
      if (res.ok) mode.textContent = "Mode: " + ((await res.json()).title || "");
    } catch (err) {
      console.error(err);
    }
  }

  function changed() {
    if (typeof onChange === "function") onChange();
  }

  next.addEventListener("click", async () => {
    next.disabled = true;
    try {
      const data = await post("/api/demo/time-travel");
      showClock(data.clock);
      showToast(["Jumped to " + data.jumped_to.label + " · " + data.jumped_to.at_label, data.hint]);
      changed();
    } catch (err) {
      console.error(err);
      showToast([FAILED]);
    } finally {
      next.disabled = false;
    }
  });

  let armed = null;
  function disarm() {
    clearTimeout(armed);
    armed = null;
    reset.textContent = "Reset demo";
  }

  reset.addEventListener("click", async () => {
    if (armed === null) {
      reset.textContent = "Really reset?";
      armed = setTimeout(disarm, CONFIRM_MS);
      return;
    }
    disarm();
    reset.disabled = true;
    try {
      showClock(await post("/api/demo/reset"));
      showToast(["Demo reset: clock and calls cleared"]);
      changed();
    } catch (err) {
      console.error(err);
      showToast([FAILED]);
    } finally {
      reset.disabled = false;
    }
  });

  onEvent("clock.changed", showClock);
  loadMode();
  loadClock();
}
