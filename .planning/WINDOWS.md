---
schema_version: 1
open_count: 5
waived_count: 0
fixed_count: 0
total_count: 5
last_updated: 2026-11-28T00:00:58.307Z
---

# Broken Windows Ledger

> Cross-phase defect register. With `workflow.windows_enforce` enabled, `/gsd-ship` blocks while `open_count > 0`.
> Waive with `gsd-tools windows waive <id> "<reason>"` (reason required).
> Mark fixed with `gsd-tools windows fixed <id>`.

| id | phase | kind | file | line | description | status | reason | recorded_at | resolved_at |
|----|-------|------|------|------|-------------|--------|--------|-------------|-------------|
| 1 | 01 | unrun-verify | app/web/js/samples.js |  | 01-06 human-check not run: sample viewer layout, zoom and cards at laptop width and 375 px need a browser | open |  | 2026-11-27T20:54:54.719Z |  |
| 2 | 01 | unrun-verify | .planning/phases/01-skeleton-demo-mode/01-PROBES.md |  | 01-07 Document AI probe not run: no sample photos or recorded fixtures yet (RX-03 pending) | open |  | 2026-11-28T00:00:57.905Z |  |
| 3 | 01 | unrun-verify | app/web/js/phone.js |  | 01-07 Saaras mic probe not run on Chrome desktop, Android Chrome or iPhone Safari; hold-to-talk untested in a real browser (CALL-01 pending) | open |  | 2026-11-28T00:00:58.044Z |  |
| 4 | 01 | skipped-test | tests/test_demo_assets.py |  | 6 asset tests skip until sample photos and recorded fixtures are committed | open |  | 2026-11-28T00:00:58.177Z |  |
| 5 | 01 | unrun-verify | app/web/js/phone.js |  | 01-07 human-check not run: hear Bulbul on Answer (en, hi) and hold the mic in demo mode | open |  | 2026-11-28T00:00:58.307Z |  |

````json
[
  {
    "id": 1,
    "kind": "unrun-verify",
    "phase": "01",
    "file": "app/web/js/samples.js",
    "line": null,
    "description": "01-06 human-check not run: sample viewer layout, zoom and cards at laptop width and 375 px need a browser",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-11-27T20:54:54.719Z",
    "resolved_at": null,
    "milestone": null
  },
  {
    "id": 2,
    "kind": "unrun-verify",
    "phase": "01",
    "file": ".planning/phases/01-skeleton-demo-mode/01-PROBES.md",
    "line": null,
    "description": "01-07 Document AI probe not run: no sample photos or recorded fixtures yet (RX-03 pending)",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-11-28T00:00:57.905Z",
    "resolved_at": null,
    "milestone": null
  },
  {
    "id": 3,
    "kind": "unrun-verify",
    "phase": "01",
    "file": "app/web/js/phone.js",
    "line": null,
    "description": "01-07 Saaras mic probe not run on Chrome desktop, Android Chrome or iPhone Safari; hold-to-talk untested in a real browser (CALL-01 pending)",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-11-28T00:00:58.044Z",
    "resolved_at": null,
    "milestone": null
  },
  {
    "id": 4,
    "kind": "skipped-test",
    "phase": "01",
    "file": "tests/test_demo_assets.py",
    "line": null,
    "description": "6 asset tests skip until sample photos and recorded fixtures are committed",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-11-28T00:00:58.177Z",
    "resolved_at": null,
    "milestone": null
  },
  {
    "id": 5,
    "kind": "unrun-verify",
    "phase": "01",
    "file": "app/web/js/phone.js",
    "line": null,
    "description": "01-07 human-check not run: hear Bulbul on Answer (en, hi) and hold the mic in demo mode",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-11-28T00:00:58.307Z",
    "resolved_at": null,
    "milestone": null
  }
]
````
