"""The routing eval gate (scripts/run_evals.py, data/eval/routing_eval.json): fails the suite when a hard gate fails.

The scorecard is printed in the failure message. Cases marked known_gap are listed by the runner but not counted."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import run_evals  # noqa: E402


def test_the_case_file_is_big_enough_and_labelled():
    cases = run_evals.load_cases()
    assert len(cases) >= 200
    assert len({c["id"] for c in cases}) == len(cases)
    assert sum(c["source"] == "real_log" for c in cases) >= 10
    assert all(c["source"] in ("real_log", "synthetic") and c["step"] in {"meds", "meal", "escalate", "checkin_feeling", "inbound", "welcome", "ask"} for c in cases)


def test_every_routing_gate_passes():
    card = run_evals.run()
    assert card["ok"], "\n" + run_evals.render(card)
    json.dumps({k: v for k, v in card.items() if k != "results"}, default=str)  # the --json form stays serialisable
