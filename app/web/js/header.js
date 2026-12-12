// Header: title, mode pill with capability popover (D-04), page links, and the
// time-travel clock bar (D-09). DOM is built with createElement/textContent only.
import { onEvent } from "./sse.js";

const ORDER = ["vision", "stt", "tts", "llm"];
const FALLBACK_LABELS = {
  vision: "Vision",
  stt: "Speech-to-text",
  tts: "Text-to-speech",
  llm: "LLM",
};
const NAV = [
  ["Patient chat", "/"],
  ["Setup", "/setup"],
  ["Phone", "/phone"],
  ["Dashboard", "/dashboard"],
];

async function loadCapabilities() {
  const res = await fetch("/api/capabilities");
  if (!res.ok) throw new Error("capabilities " + res.status);
  return res.json();
}

function activePath(pathname) {
  return pathname === "/caregiver" ? "/dashboard" : pathname;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function buildPopover(caps) {
  const pop = el("div", "popover");
  pop.id = "mode-popover";
  pop.setAttribute("role", "region");
  pop.setAttribute("aria-label", "What is live and what is demo");
  pop.hidden = true;
  const intro = el("p", "popover__intro", "What is live and what is demo:");
  pop.append(intro);
  for (const key of ORDER) {
    const c = caps && caps.capabilities ? caps.capabilities[key] : null;
    const row = el("div", "popover__row");
    const top = el("div", "row");
    top.append(el("strong", "", c ? c.label : FALLBACK_LABELS[key]));
    const live = c && c.mode === "live";
    const chip = el("span", "chip " + (live ? "chip--live" : "chip--demo"), live ? "Live" : "Demo");
    top.append(chip);
    row.append(top);
    row.append(el("div", "muted", c ? c.detail : "Status unavailable"));
    pop.append(row);
  }
  return pop;
}

// ---- time-travel clock bar (D-09) -----------------------------------------

const CLOCK_TICK_MS = 30000;
const TOAST_MS = 6000;

// "Fri 13:29 IST", from a Date, always in Asia/Kolkata.
function formatIst(date) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(date);
  const get = (type) => (parts.find((p) => p.type === type) || {}).value || "";
  return get("weekday") + " " + get("hour") + ":" + get("minute") + " IST";
}

function showToast(lines) {
  for (const old of document.querySelectorAll(".toast")) old.remove();
  const toast = el("div", "toast", lines.filter(Boolean).join(" — "));
  toast.setAttribute("role", "status");
  document.body.append(toast);
  setTimeout(() => toast.remove(), TOAST_MS);
}

function mountClockBar(bar) {
  // Server time at the last fetch plus the local time since then, so the label keeps
  // moving without polling and still shows the app clock, not the browser clock.
  let serverMs = null;
  let fetchedAt = 0;
  let offsetSeconds = 0;
  let offsetLabel = "";

  // The clock label and the offset tag stay in the header row: the tag shows whenever the clock is shifted (D-09), even
  // while the Demo controls are collapsed. Next slot and Reset are demo tools and live only inside the labelled panel.
  const row = el("div", "row");
  const label = el("strong", "clock-label", "—");
  label.id = "clock-label";
  const tag = el("span", "offset-tag");
  tag.id = "offset-tag";
  const toggle = el("button", "demo-toggle", "Demo controls");
  toggle.type = "button";
  toggle.setAttribute("aria-expanded", "false");
  toggle.setAttribute("aria-controls", "demo-controls");
  row.append(label, tag, toggle);

  const panel = el("div", "demo-controls");
  panel.id = "demo-controls";
  panel.setAttribute("role", "region");
  panel.setAttribute("aria-label", "Demo controls");
  panel.hidden = true; // collapsed by default
  const note = el(
    "p",
    "demo-controls__note",
    "For judges: these controls move the app clock to show the reminders. They are not part of the product.",
  );
  const reset = el("a", "clock-reset", "Reset");
  reset.href = "#";
  reset.setAttribute("role", "button");
  const next = el("button", "btn btn--primary", "⏩ Next slot");
  next.type = "button";
  next.id = "next-slot";
  const actions = el("div", "row");
  actions.append(next, reset);
  panel.append(note, actions);
  bar.append(row, panel);

  toggle.addEventListener("click", () => {
    panel.hidden = !panel.hidden;
    toggle.setAttribute("aria-expanded", panel.hidden ? "false" : "true");
  });

  function render() {
    if (serverMs === null) return;
    label.textContent = formatIst(new Date(serverMs + (Date.now() - fetchedAt)));
    const shifted = offsetSeconds !== 0;
    tag.hidden = !shifted;
    reset.hidden = !shifted;
    tag.textContent = shifted ? offsetLabel : "";
  }

  function apply(clock) {
    serverMs = new Date(clock.now_iso).getTime();
    fetchedAt = Date.now();
    offsetSeconds = clock.offset_seconds;
    offsetLabel = clock.offset_label;
    render();
  }

  async function refresh() {
    try {
      const res = await fetch("/api/clock");
      if (!res.ok) throw new Error("clock " + res.status);
      apply(await res.json());
    } catch (err) {
      console.error(err);
    }
  }

  next.addEventListener("click", async () => {
    next.disabled = true;
    try {
      const res = await fetch("/api/demo/time-travel", { method: "POST" });
      if (!res.ok) throw new Error("time-travel " + res.status);
      const data = await res.json();
      apply(data.clock);
      showToast(["Jumped to " + data.jumped_to.label + " · " + data.jumped_to.at_label, data.hint]);
    } catch (err) {
      console.error(err);
      showToast(["Could not move the clock. Try again."]);
    } finally {
      next.disabled = false;
    }
  });

  reset.addEventListener("click", async (event) => {
    event.preventDefault();
    try {
      const res = await fetch("/api/demo/reset", { method: "POST" });
      if (!res.ok) throw new Error("reset " + res.status);
      apply(await res.json());
      showToast(["Demo reset: clock and calls cleared"]);
    } catch (err) {
      console.error(err);
    }
  });

  onEvent("clock.changed", apply);
  setInterval(render, CLOCK_TICK_MS);
  refresh();
}

async function buildHeader(headerEl) {
  let caps = null;
  try {
    caps = await loadCapabilities();
  } catch (err) {
    // Keep the safe "demo mode" defaults if the API is unreachable.
    console.error(err);
  }

  // The pill reads "Live" only when every capability is live (INFRA-02), "Demo mode" when
  // none is, and "Partly live" for a mix. Computed from the per-capability modes.
  const isLive = (k) => !!(caps && caps.capabilities && caps.capabilities[k] && caps.capabilities[k].mode === "live");
  const pillText = ORDER.every(isLive) ? "Live" : ORDER.some(isLive) ? "Partly live" : "Demo mode";
  const title = caps && caps.title ? caps.title : "Nadi — demo mode";
  document.title = title;

  headerEl.textContent = "";

  const top = el("div", "app-header__top");
  const h1 = el("h1", "", title);
  h1.id = "app-title";

  const wrap = el("div", "mode-wrap");
  const pill = el("button", "pill", pillText);
  pill.id = "mode-badge";
  pill.type = "button";
  pill.setAttribute("aria-haspopup", "true");
  pill.setAttribute("aria-expanded", "false");
  pill.setAttribute("aria-controls", "mode-popover");
  const popover = buildPopover(caps);
  wrap.append(pill, popover);
  top.append(h1, wrap);

  const nav = el("nav", "app-nav");
  nav.setAttribute("aria-label", "Pages");
  const here = activePath(location.pathname);
  for (const [label, href] of NAV) {
    const a = el("a", "nav-link", label);
    a.href = href;
    if (href === here) a.setAttribute("aria-current", "page");
    nav.append(a);
  }

  const clockBar = el("div");
  clockBar.id = "clock-bar";

  headerEl.append(top, nav, clockBar);
  mountClockBar(clockBar);

  function setOpen(open) {
    popover.hidden = !open;
    pill.setAttribute("aria-expanded", open ? "true" : "false");
  }

  pill.addEventListener("click", (event) => {
    event.stopPropagation();
    setOpen(popover.hidden);
  });
  document.addEventListener("click", (event) => {
    if (!popover.hidden && !wrap.contains(event.target)) setOpen(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !popover.hidden) {
      setOpen(false);
      pill.focus();
    }
  });
}

// Returns a promise that resolves once the header is rendered.
export function mountHeader(headerEl) {
  return buildHeader(headerEl);
}
