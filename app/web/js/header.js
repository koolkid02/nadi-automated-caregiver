// Header: title, mode pill with capability popover (D-04), page links.
// DOM is built with createElement/textContent only.

const ORDER = ["vision", "stt", "tts", "llm"];
const FALLBACK_LABELS = {
  vision: "Vision",
  stt: "Speech-to-text",
  tts: "Text-to-speech",
  llm: "LLM",
};
const NAV = [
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
  return pathname === "/" ? "/setup" : pathname;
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

async function buildHeader(headerEl) {
  let caps = null;
  try {
    caps = await loadCapabilities();
  } catch (err) {
    // Keep the safe "demo mode" defaults if the API is unreachable.
    console.error(err);
  }

  // The pill may only read "Live" when the server says nothing is demo (INFRA-02).
  const anyDemo = !caps || caps.demo || ORDER.some((k) => !caps.capabilities || !caps.capabilities[k] || caps.capabilities[k].mode !== "live");
  const title = caps && caps.title ? caps.title : "Nadi — demo mode";
  document.title = title;

  headerEl.textContent = "";

  const top = el("div", "app-header__top");
  const h1 = el("h1", "", title);
  h1.id = "app-title";

  const wrap = el("div", "mode-wrap");
  const pill = el("button", "pill", anyDemo ? "Demo mode" : "Live");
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

  // Slot for the time-travel bar (plan 01-04).
  const clockBar = el("div");
  clockBar.id = "clock-bar";

  headerEl.append(top, nav, clockBar);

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
