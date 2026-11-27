---
phase: 01-skeleton-demo-mode
plan: 02
subsystem: ui
tags: [split-view, vanilla-js, css, mode-pill, popover, dashboard, demo-mode]

requires:
  - phase: 01-01
    provides: "/api/capabilities, GET /api/patient, profile form, static mount, test and smoke scripts"
provides:
  - "Routes /, /setup, /dashboard (shared shell) and /phone (full-screen phone page)"
  - "Split view: caregiver pane left, patient phone pane right at 900 px or wider (D-01); phone hidden below 900 px except on /phone"
  - "header.js mountHeader: title, mode pill, per-capability popover, Setup/Phone/Dashboard links, empty #clock-bar slot"
  - "phone.js mountPhone idle call card; dashboard.js profile, caregiver (masked phone) and two separate consent rows"
  - "Phase 1 UI kit in app.css covering every component class later plans need"
  - "#samples-section container in setup.js for plan 01-06"
affects: [01-03, 01-04, 01-05, 01-06, 01-07]

actuals:
  tokens: 7319
  tasks: 2
  commits: 2
plan_head_before: 06f666a2c50c0f5c76588d84109b941f23a12e66
plan_head_after: 8705773b1cb6d4546916c581452bfe7862d09bec

tech-stack:
  added: []
  patterns:
    - "One app.js router serves every page; the path decides what mounts on #caregiver-pane and #phone-pane"
    - "Pill rule enforced page-side: 'Live' only when the server and every capability row say live"
    - "UI components are CSS classes defined once in app.css; later plans add JS only"
    - "DOM built with createElement/textContent only; zero innerHTML"

key-files:
  created:
    - app/web/phone.html
    - app/web/js/header.js
    - app/web/js/phone.js
    - app/web/js/dashboard.js
    - tests/test_pages.py
  modified:
    - app/api/pages.py
    - app/web/index.html
    - app/web/js/app.js
    - app/web/js/setup.js
    - app/web/css/app.css

key-decisions:
  - "Static header markup (title plus pill with id mode-badge) stays in the HTML as the safe default; header.js rebuilds it, so a failed /api/capabilities call still reads 'demo mode'"
  - "Pill reads Live only if the server says demo is false AND every one of the four capability rows is live (defensive double check for INFRA-02)"
  - "Ring sound skipped in Phase 1 (D-05 discretion): browsers block audio before the Answer tap"
  - "Dashboard key/value rows stack vertically under 480 px so long values such as the consent date do not wrap one word per line"

patterns-established:
  - "mountX(el) module per page region, imported by app.js"
  - "mountHeader returns a promise; app.js awaits it before routing so document.title is set first"

requirements-completed: [INFRA-01, INFRA-02]

duration: 4 min
completed: 2026-11-28
status: complete
---

# Phase 1 Plan 02: Caregiver Shell Summary

**Split-view shell (caregiver pages left, patient phone right at 900 px+) with a warm saffron-on-cream UI kit, page links, a mode pill whose popover lists Vision, Speech-to-text, Text-to-speech and LLM as Live or Demo, and a dashboard showing the profile, a masked caregiver phone and two separate consents.**

## Accomplishments

- Tracer (Task 1, commit 40b5e32): `/`, `/setup`, `/dashboard` serve the shared shell; `/phone` serves a phone-only page. `header.js` fetches `/api/capabilities`, sets the title, and renders the pill with `aria-haspopup`/`aria-expanded`. The popover closes on Escape, an outside click, or a second click on the pill. Nav links carry `aria-current` on the active page, and an empty `#clock-bar` slot is left for plan 01-04.
- Tracer feedback gate: the plan's three automated checks (pages and capabilities tests, JS syntax check, compose smoke) were re-run on the committed tree and passed before Task 2 started.
- Task 2 (commit 8705773): `app.css` is the Phase 1 UI kit. It has the palette and font stack from the plan, 18 px body text, 48 px minimum height on buttons, inputs and nav links, focus rings, and the two-column grid at `min-width: 900px`. All 38 component classes listed under the plan's artifacts are defined, so plans 01-04, 01-05 and 01-06 add JS only. The ringing pulse is turned off under `prefers-reduced-motion`. `.conf` is a coloured dot plus a word (never colour alone).
- Dashboard: Patient card (name, language, four meal times), Caregiver card (phone shown as `+91 •••••• 6780`), Consents card with "Patient agrees to calls" and "Caregiver may see adherence" as separate Yes/No rows plus the recorded date in IST. With no profile it shows "No patient profile yet" and a link to /setup.
- Prohibition check (INFRA-02): `tests/test_pages.py` asserts that with no key the capabilities endpoint says demo with four demo rows in the order Vision, Speech-to-text, Text-to-speech, LLM, and that the page code can only print "Live" when no row is non-live.
- Headless Chrome screenshots at 1280 px and at 375 px (iframe harness) showed: split view on /dashboard, no phone card on /setup at 375 px, /phone full width at 375 px, no sideways scroll.

## Task Commits

1. Task 1 (tracer): 40b5e32 `feat(01-02): split-view shell with page links and capability popover (tracer)`
2. Task 2: 8705773 `feat(01-02): warm UI kit, responsive collapse, dashboard profile and consent summary`

## Verification

- `bash scripts/test.sh`: 47 passed (17 new in `tests/test_pages.py` plus the 30 from plan 01-01).
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0.
- `bash scripts/smoke.sh`: SMOKE OK.
- Acceptance greps all pass: `"/phone"` in pages.py (1), `phone-pane` in phone.html (1), `export function mountHeader` (1), `aria-expanded` (2), `export function mountPhone` (1), `innerHTML` across `app/web/js` (0), `--accent: #E8890C` (1), `min-width: 900px` (1), `prefers-reduced-motion` (1), five named classes (7 lines), `samples-section` in setup.js (2), `Caregiver may see adherence` (1).

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] mountHeader was `export async function`, failing its own acceptance grep**
- **Found during:** Task 1 acceptance check
- **Issue:** The criterion `grep -c 'export function mountHeader' == 1` returned 0 because the first draft was `export async function mountHeader`.
- **Fix:** Internal `async function buildHeader`; the exported `mountHeader(headerEl)` is a plain function returning its promise. Behaviour is unchanged (app.js still awaits it).
- **Files modified:** `app/web/js/header.js`
- **Commit:** 40b5e32 (fixed before the commit)

**2. [Rule 1 - Bug] Consent date wrapped one word per line at 375 px**
- **Found during:** Task 2 screenshot review
- **Issue:** The two-column key/value grid squeezed long values on narrow screens.
- **Fix:** Under 480 px the rows stack (label above value).
- **Files modified:** `app/web/css/app.css`
- **Commit:** 8705773

**3. [Rule 2 - Missing critical] Pill could read "Live" if the server flagged demo false but a row was missing**
- **Found during:** Task 1
- **Issue:** Relying on one boolean alone is weaker than the INFRA-02 prohibition needs.
- **Fix:** `header.js` also requires all four rows to be present and live before it prints "Live"; an unreachable API falls back to "Demo mode".
- **Files modified:** `app/web/js/header.js`
- **Commit:** 40b5e32

**Total deviations:** 3 auto-fixed (2 Rule 1, 1 Rule 2). **Impact:** none on scope.

## Deferred Issues

- The Task 2 `<human-check>` (laptop and 375 px layout, popover opens and closes with Escape, dashboard content) was not done by a person. I checked the layout and dashboard through headless Chrome screenshots, but I did not click the pill in a browser, so the popover open, Escape and outside-click behaviour is covered by code reading and the page tests only. It stays open for end-of-phase verification, together with the plan 01-01 profile-form check.
- Starlette `TestClient` httpx deprecation warning (carried over from 01-01, out of scope).

## Known Stubs

None. `dashboard.js` and `phone.js` are complete for Phase 1; the phone card is intentionally idle until plan 01-04 adds ringing.

## Threat Flags

None beyond the plan's threat model. Mitigations done: T-01-07 (createElement/textContent only; `grep -c innerHTML` over `app/web/js` is 0), T-01-08 (caregiver phone masked to the last 4 digits), T-01-SC (no packages added).

## Self-Check: PASSED

- Files exist: app/web/phone.html, app/web/js/header.js, app/web/js/phone.js, app/web/js/dashboard.js, tests/test_pages.py, app/api/pages.py, app/web/css/app.css.
- Commits 40b5e32 and 8705773 are ancestors of HEAD.
- `bash scripts/test.sh` runs 47 passed; `bash scripts/smoke.sh` prints SMOKE OK.
