"""Dev-only trace viewer. These routes answer 404 unless NADI_DEBUG_TRACE=1 (the trace holds the patient's words)."""

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from app import debug_trace

router = APIRouter()

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Nadi debug trace</title>
<style>
:root{--bg:#fff;--fg:#1c1b1f;--mut:#625b71;--card:#f4f1f8;--line:#d6d0e0;--warn:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#141218;--fg:#e6e0e9;--mut:#b0a8bd;--card:#211f26;--line:#3a3544;--warn:#f2b8b5}}
body{margin:0;padding:16px;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,sans-serif}
.warn{color:var(--warn);font-weight:600}.bar{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin:8px 0 16px}
button{font:inherit;padding:6px 12px}.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:0 0 10px}
.h{font-weight:600}.k{color:var(--mut)}.said{margin:2px 0 0 12px}code{font-size:12px}
</style></head><body>
<h1>Nadi debug trace</h1>
<p class="warn">Developer only. This holds what the patient said. Never enable NADI_DEBUG_TRACE in a real deployment.</p>
<div class="bar"><button id="copy" type="button">Copy</button><label><input id="auto" type="checkbox"> Auto-refresh (3 s)</label>
<button id="now" type="button">Refresh</button><span id="stamp" class="k"></span></div>
<div id="list"></div>
<script>
let rows = [], timer = null;
const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
function line(parent, key, value) {
  if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) return;
  const p = el("div"); p.appendChild(el("span", "k", key + ": "));
  p.appendChild(el("span", "", typeof value === "string" ? value : JSON.stringify(value))); parent.appendChild(p);
}
function render() {
  const list = document.getElementById("list"); list.replaceChildren();
  if (!rows.length) list.appendChild(el("p", "k", "No records yet."));
  for (const r of rows) {
    const c = el("div", "card");
    c.appendChild(el("div", "h", `${r.at || ""}  ${r.kind || ""}  ${r.call_kind || ""}${r.call_id ? " #" + r.call_id : ""}`));
    if (r.kind !== "turn") { line(c, "data", Object.fromEntries(Object.entries(r).filter(([k]) => !["at", "kind"].includes(k)))); list.appendChild(c); continue; }
    line(c, "step before", r.step); line(c, "heard", r.heard); line(c, "tap", r.tap); line(c, "source", r.source);
    line(c, "readings", r.readings); line(c, "decision", r.decision);
    if (r.said && r.said.length) { c.appendChild(el("div", "k", "Nadi said:")); for (const s of r.said) c.appendChild(el("div", "said", (s.phrase_id ? "[" + s.phrase_id + "] " : "") + (s.text || ""))); }
    line(c, "events", r.events); line(c, "outcome", r.outcome);
    list.appendChild(c);
  }
}
async function load() {
  try { const res = await fetch("/api/debug/trace?limit=60", {cache: "no-store"}); rows = (await res.json()).records || []; render();
    document.getElementById("stamp").textContent = "updated " + new Date().toLocaleTimeString(); } catch (e) { document.getElementById("stamp").textContent = "load failed"; }
}
document.getElementById("now").onclick = load;
document.getElementById("auto").onchange = (e) => { clearInterval(timer); if (e.target.checked) timer = setInterval(load, 3000); };
document.getElementById("copy").onclick = async () => { const text = JSON.stringify(rows, null, 2);
  try { await navigator.clipboard.writeText(text); } catch (e) { const t = el("textarea"); t.value = text; document.body.appendChild(t); t.select(); document.execCommand("copy"); t.remove(); } };
load();
</script></body></html>
"""


def _require_on() -> None:
    if not debug_trace.enabled():
        raise HTTPException(status_code=404, detail="Not Found")


@router.get("/debug/trace", include_in_schema=False)
def trace_page() -> HTMLResponse:
    _require_on()
    return HTMLResponse(PAGE, headers={"Cache-Control": "no-store"})


@router.get("/api/debug/trace", include_in_schema=False)
def trace_json(request: Request, limit: int = 50) -> dict[str, Any]:
    _require_on()
    limit = max(1, min(int(limit), 500))
    return {"records": debug_trace.recent(request.app.state.settings.nadi_runtime_dir, limit)}
