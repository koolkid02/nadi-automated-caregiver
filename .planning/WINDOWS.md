---
schema_version: 1
open_count: 1
waived_count: 0
fixed_count: 0
total_count: 1
last_updated: 2026-11-27T20:54:54.719Z
---

# Broken Windows Ledger

> Cross-phase defect register. With `workflow.windows_enforce` enabled, `/gsd-ship` blocks while `open_count > 0`.
> Waive with `gsd-tools windows waive <id> "<reason>"` (reason required).
> Mark fixed with `gsd-tools windows fixed <id>`.

| id | phase | kind | file | line | description | status | reason | recorded_at | resolved_at |
|----|-------|------|------|------|-------------|--------|--------|-------------|-------------|
| 1 | 01 | unrun-verify | app/web/js/samples.js |  | 01-06 human-check not run: sample viewer layout, zoom and cards at laptop width and 375 px need a browser | open |  | 2026-11-27T20:54:54.719Z |  |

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
  }
]
````
