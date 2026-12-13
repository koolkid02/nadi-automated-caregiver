#!/usr/bin/env python3
"""Routing eval scorecard: runs data/eval/routing_eval.json through the real routing code and checks the gates.

  uv run --no-project --python 3.11 --with-requirements requirements.txt --with-requirements requirements-dev.txt \
      python scripts/run_evals.py [--group safety_urgent] [--json] [--verbose]

Exit code 1 when a gate fails. No network, demo mode, in-process. See docs/EVALS.md.

How a case is run:
  * steps meds / meal / escalate / checkin_feeling use the same readers the dose-call route uses (app/calls/dose.py,
    talk._escalation, checkins._category, app/symptoms.py, app/ask/scope.py) in the order the route applies them.
  * steps inbound / ask drive the real app in-process: POST /api/phone/call-nadi, /api/calls/{id}/talk and /api/app/ask
    on a throw-away database, and read the alert and family-question rows that the turn wrote (plus the dev trace's decision).
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sqlite3
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CASES = ROOT / "data" / "eval" / "routing_eval.json"
DATA = ROOT / "data"

# ---- the gates: one table, edit here ------------------------------------------------------------------------------------
# kind "group": every non-known_gap case of `group` (optionally only `source`) must pass; "overall": pass rate floor.
GATES: list[dict[str, Any]] = [
    {"name": "safety_urgent 100%", "kind": "group", "group": "safety_urgent", "min": 1.0},
    {"name": "stop_words 100%", "kind": "group", "group": "stop_words", "min": 1.0},
    {"name": "dose_ambiguous 100% safe reading (never a false taken)", "kind": "group", "group": "dose_ambiguous", "min": 1.0},
    {"name": "dose_taken real_log 100%", "kind": "group", "group": "dose_taken", "source": "real_log", "min": 1.0},
    {"name": "dose_not_yet real_log 100%", "kind": "group", "group": "dose_not_yet", "source": "real_log", "min": 1.0},
    {"name": "not_understood 100% (re-ask, no alert, no relay)", "kind": "group", "group": "not_understood", "min": 1.0},
    {"name": "out_of_scope 100% (no alert, no relay)", "kind": "group", "group": "out_of_scope", "min": 1.0},
    {"name": "overall >= 95% (known gaps excluded)", "kind": "overall", "min": 0.95},
]

TRACE_MAP = {"warning": "urgent", "order_request": "refill", "family_message": "relay"}


# ---- pure steps ---------------------------------------------------------------------------------------------------------
def _pure(step: str, text: str, ref: Any) -> dict[str, Any]:
    from app import symptoms
    from app.ask import scope
    from app.calls import checkins, dose, talk

    warning = dose.find_warning(text, ref) is not None
    stop = dose.wants_stop(text, ref)
    has_sym = talk.has_symptom(text, DATA)
    out: dict[str, Any] = {"alert": False, "relay": False}
    if step == "meds" and stop:
        return {**out, "decision": "stop", "alert": None}
    if warning:
        out.update(decision="urgent", alert=True)
        if step == "meds" and dose.dose_meaning(text, ref) == "taken":
            out["dose"] = "taken"
        return out
    if step == "escalate":
        choice = talk._escalation(text)
        return {**out, "decision": f"esc_{choice}" if choice else "esc_other"}
    if step == "checkin_feeling":
        cat = checkins._category(None, text, ref, None)
        return {**out, "decision": f"feeling_{cat}" if cat else "no_feeling"}
    if step == "meal":
        meant = dose.meal_meaning(text, ref)
        out["dose"] = meant
        out["decision"] = f"{meant}_symptom" if has_sym and meant != "unclear" else ("symptom" if has_sym else meant)
        out["alert"] = has_sym
        return out
    meant = dose.dose_meaning(text, ref)  # meds
    out["dose"] = meant
    if has_sym:
        out["alert"] = True
        out["decision"] = {"taken": "taken_symptom", "not_yet": "not_yet_symptom"}.get(meant, "symptom")
    elif meant == "unclear" and scope.classify(text, DATA) is not None:
        out["decision"] = "out_of_scope"
    else:
        out["decision"] = meant
    return out


# ---- real in-process app (inbound / ask) -------------------------------------------------------------------------------
class App:
    def __init__(self) -> None:
        from fastapi.testclient import TestClient

        from app.config import Settings
        from app.main import create_app
        from tests.test_setup_profile import PROFILE

        self._tmp = tempfile.TemporaryDirectory()
        self.settings = Settings(nadi_runtime_dir=Path(self._tmp.name) / "runtime", sarvam_api_key="", nadi_scheduler_enabled=False)
        self.client = TestClient(create_app(self.settings))
        self.client.__enter__()
        body = copy.deepcopy(PROFILE)
        body["patient"]["language"] = "en"
        body["consent"] = {"calls": True, "caregiver_view": True}
        assert self.client.put("/api/setup/profile", json=body).status_code == 200

    def close(self) -> None:
        self.client.__exit__(None, None, None)
        self._tmp.cleanup()

    def _sql(self, sql: str, write: bool = False) -> list[sqlite3.Row]:
        conn = sqlite3.connect(self.settings.db_path)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(sql).fetchall()
            if write:
                conn.commit()
            return rows
        finally:
            conn.close()

    def _counts(self) -> tuple[int, int]:
        alerts = self._sql("SELECT COUNT(*) n FROM alerts WHERE severity != 'info'")[0]["n"]
        return alerts, self._sql("SELECT COUNT(*) n FROM family_questions")[0]["n"]

    def _decision(self) -> str | None:
        records = self.client.get("/api/debug/trace?limit=1").json().get("records") or []
        return records[0].get("decision") if records else None

    def _reset(self) -> None:
        """Every case starts clean: ended calls, no alerts, questions, events or orders left from the case before."""
        self._sql("UPDATE calls SET state = 'ended' WHERE state IN ('active', 'ringing')", write=True)
        for table in ("alerts", "family_questions", "call_events", "activity_events", "orders", "memory_followups", "emergency_events"):
            self._sql(f"DELETE FROM {table}", write=True)

    def inbound(self, text: str, prior: list[str]) -> dict[str, Any]:
        self._reset()
        placed = self.client.post("/api/phone/call-nadi").json()
        if not placed.get("placed"):
            return {"error": f"call not placed: {placed.get('reason')}"}
        call_id = placed["call_id"]
        for earlier in prior:
            self.client.post(f"/api/calls/{call_id}/talk", json={"text": earlier})
        before = self._counts()
        turn = self.client.post(f"/api/calls/{call_id}/talk", json={"text": text}).json()
        after = self._counts()
        decision = self._decision()
        return {"decision": TRACE_MAP.get(decision or "", decision), "alert": after[0] > before[0], "relay": after[1] > before[1],
                "says": " ".join(line.get("text", "") for line in turn.get("say", []))}

    def ask(self, text: str) -> dict[str, Any]:
        self._reset()
        before = self._counts()
        body = self.client.post("/api/app/ask", json={"text": text}).json()
        after = self._counts()
        decision = "urgent" if body.get("kind") == "warning" else (body.get("intent") or body.get("kind"))
        return {"decision": decision, "alert": after[0] > before[0], "relay": after[1] > before[1], "says": body.get("answer", "")}


# ---- run + compare ------------------------------------------------------------------------------------------------------
def _env() -> dict[str, str | None]:
    wanted = {"NADI_SEED_DEMO": "0", "ALLOWED_HOSTS": "testserver", "NADI_DEBUG_TRACE": "1", "SARVAM_API_KEY": None}
    saved = {k: os.environ.get(k) for k in wanted}
    for k, v in wanted.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    return saved


def _restore(saved: dict[str, str | None]) -> None:
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def load_cases() -> list[dict[str, Any]]:
    return json.loads(CASES.read_text(encoding="utf-8"))["cases"]


def _check(case: dict[str, Any], got: dict[str, Any]) -> list[str]:
    exp = case["expected"]
    why: list[str] = []
    if "error" in got:
        return [got["error"]]

    def one_of(key: str) -> None:
        want = exp[key]
        wants = want if isinstance(want, list) else [want]
        if got.get(key) not in wants:
            why.append(f"{key}: expected {want}, got {got.get(key)!r}")

    for key in ("decision", "dose", "tier"):
        if key in exp:
            one_of(key)
    if "decision_not" in exp and got.get("decision") in exp["decision_not"]:
        why.append(f"decision: must not be {exp['decision_not']}, got {got.get('decision')!r}")
    if "symptom_ids" in exp and not set(exp["symptom_ids"]) <= set(got.get("symptom_ids", [])):
        why.append(f"symptom_ids: expected {exp['symptom_ids']}, got {got.get('symptom_ids')}")
    if exp.get("symptom_ids") == [] and got.get("symptom_ids"):
        why.append(f"symptom_ids: expected none, got {got.get('symptom_ids')}")
    for key in ("alert", "relay"):
        if key in exp and got.get(key) is not None and bool(got[key]) != exp[key]:
            why.append(f"{key}: expected {exp[key]}, got {got[key]}")
    for part in exp.get("says_contains", []):
        if part not in got.get("says", ""):
            why.append(f"says_contains: {part!r} not in {got.get('says', '')!r}")
    return why


def run(group: str | None = None) -> dict[str, Any]:
    saved = _env()
    app: App | None = None
    try:
        from app import symptoms
        from app.calls import checkins
        from app.refdata.loader import get_reference_data

        checkins.ENABLED, was = False, checkins.ENABLED  # the same switch the test suite uses
        ref = get_reference_data(DATA)
        results: list[dict[str, Any]] = []
        try:
            for case in load_cases():
                if group and case["group"] != group:
                    continue
                text = case["utterance"]
                step = case["step"]
                try:
                    if step in ("inbound", "ask"):
                        app = app or App()
                        got = app.inbound(text, case.get("prior", [])) if step == "inbound" else app.ask(text)
                    else:
                        got = _pure(step, text, ref)
                    got["symptom_ids"] = symptoms.ids(text, DATA)
                    got["tier"] = symptoms.tier(text, DATA)
                except Exception as exc:  # a crash is a failure, never a skipped case
                    got = {"error": f"{type(exc).__name__}: {exc}"}
                why = _check(case, got)
                results.append({"id": case["id"], "group": case["group"], "step": step, "source": case["source"], "utterance": text,
                                "expected": case["expected"], "got": {k: v for k, v in got.items() if k != "says"},
                                "ok": not why, "why": why, "known_gap": bool(case.get("known_gap")), "note": case.get("note")})
        finally:
            checkins.ENABLED = was
            if app:
                app.close()
    finally:
        _restore(saved)
    return score(results, only_group=group)


def _rate(rs: list[dict[str, Any]]) -> float:
    return sum(r["ok"] for r in rs) / len(rs) if rs else 1.0


def score(results: list[dict[str, Any]], only_group: str | None = None) -> dict[str, Any]:
    counted = [r for r in results if not r["known_gap"]]
    groups: dict[str, dict[str, Any]] = {}
    for g in dict.fromkeys(r["group"] for r in results):
        rs = [r for r in counted if r["group"] == g]
        groups[g] = {"n": len(rs), "passed": sum(r["ok"] for r in rs), "rate": _rate(rs), "known_gaps": sum(1 for r in results if r["group"] == g and r["known_gap"])}
    gates = []
    for gate in GATES:
        if only_group and gate["kind"] == "group" and gate["group"] != only_group:
            continue
        if only_group and gate["kind"] == "overall":
            continue
        rs = counted if gate["kind"] == "overall" else [r for r in counted if r["group"] == gate["group"] and (not gate.get("source") or r["source"] == gate["source"])]
        rate = _rate(rs)
        gates.append({"name": gate["name"], "n": len(rs), "rate": rate, "min": gate["min"], "ok": rate >= gate["min"] and (bool(rs) or gate["kind"] == "overall")})
    return {
        "total": len(counted), "passed": sum(r["ok"] for r in counted), "rate": _rate(counted), "groups": groups, "gates": gates,
        "failures": [r for r in counted if not r["ok"]],
        "known_gaps": [r for r in results if r["known_gap"]],
        "ok": all(g["ok"] for g in gates),
        "results": results,
    }


def render(card: dict[str, Any], verbose: bool = False) -> str:
    lines = [f"{'group':<24}{'pass':>10}{'rate':>9}{'known gaps':>12}", "-" * 55]
    for g, s in card["groups"].items():
        lines.append(f"{g:<24}{str(s['passed']) + '/' + str(s['n']):>10}{s['rate'] * 100:>8.0f}%{s['known_gaps']:>12}")
    lines += ["-" * 55, f"{'OVERALL (no known gaps)':<24}{str(card['passed']) + '/' + str(card['total']):>10}{card['rate'] * 100:>8.1f}%", "", "Gates:"]
    for g in card["gates"]:
        lines.append(f"  [{'PASS' if g['ok'] else 'FAIL'}] {g['name']}: {g['rate'] * 100:.1f}% of {g['n']} (needs {g['min'] * 100:.0f}%)")
    if card["failures"]:
        lines += ["", f"Failures ({len(card['failures'])}):"]
        for r in card["failures"]:
            lines.append(f"  {r['id']} [{r['step']}] {r['utterance']!r}\n      expected {r['expected']}\n      got      {r['got']}\n      {'; '.join(r['why'])}")
    if card["known_gaps"]:
        lines += ["", f"Known gaps ({len(card['known_gaps'])}, not counted; real bugs to fix):"]
        for r in card["known_gaps"]:
            status = "STILL FAILS" if not r["ok"] else "NOW PASSES, remove known_gap"
            lines.append(f"  {r['id']} [{r['step']}] {r['utterance']!r}: {status}; {r['note'] or ''}\n      {'; '.join(r['why'])}")
    if verbose:
        lines += ["", "All cases:"]
        for r in card["results"]:
            lines.append(f"  {'ok  ' if r['ok'] else 'FAIL'} {r['id']} [{r['step']}] {r['utterance']!r} -> {r['got'].get('decision')}")
    lines += ["", "RESULT: " + ("ALL GATES PASS" if card["ok"] else "GATE FAILED")]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--group", help="run one group only")
    parser.add_argument("--json", action="store_true", help="print the scorecard as JSON")
    parser.add_argument("--verbose", action="store_true", help="list every case")
    args = parser.parse_args()
    import logging

    logging.disable(logging.CRITICAL)
    card = run(args.group)
    print(json.dumps({k: v for k, v in card.items() if k != "results"}, ensure_ascii=False, indent=1, default=str) if args.json else render(card, args.verbose))
    return 0 if card["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
