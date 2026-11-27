"""Write the `probe:stt` block of 01-PROBES.md from the /probe page's log.

Run it with:  bash scripts/probes/run.sh scripts/probes/report_stt.py

Reads data/runtime/probes/stt.jsonl (inside the nadi-data volume when run through
run.sh), renders it with the same function the /api/probe/stt/report.md route
uses, and replaces the block. A browser with no recorded tries is listed as
"not run", and a missing log (the probe session has not happened yet) gives a
block that says so. Nothing here ever invents a result or touches Sarvam.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app.api.probe import FAMILIES, build_report
from app.clock import Clock
from scripts.probes.probe_docai import DEFAULT_PROBES_FILE, write_probe_block

DEFAULT_LOG = "data/runtime/probes/stt.jsonl"
NOT_RUN = "not run (skipped by user, to run later)"
RUN_HINT = (
    "To run it: start the app with NADI_ENABLE_PROBE=true, open /probe in each browser "
    "(Android and iPhone need an HTTPS tunnel), record two English and two Hindi tries, "
    "then run bash scripts/probes/run.sh scripts/probes/report_stt.py."
)
MAIN_FAMILIES = FAMILIES[:3]  # the three browsers ROADMAP SC5 names; "Other" only if it was used


def read_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def render_block(rows: list[dict[str, Any]], run_at: str) -> str:
    lines = ["## Saaras speech-to-text from browser recordings", ""]
    if not rows:
        lines += [f"- {family}: {NOT_RUN}" for family in MAIN_FAMILIES]
        lines += ["", "No recordings are logged yet, so there is no GO or FALLBACK decision.", RUN_HINT]
    else:
        report = build_report(rows)
        for family in MAIN_FAMILIES:
            report = report.replace(f"- {family}: NOT TESTED", f"- {family}: {NOT_RUN}")
        report = report.replace("- Other: NOT TESTED\n", "")
        lines.append(report.rstrip())
    lines += ["", f"Run at {run_at}."]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-file", default=DEFAULT_LOG)
    parser.add_argument("--probes-file", default=DEFAULT_PROBES_FILE)
    args = parser.parse_args(argv)
    rows = read_rows(Path(args.log_file))
    block = render_block(rows, Clock().now_iso())
    write_probe_block(Path(args.probes_file), "stt", block)
    print(f"probe:stt block written from {len(rows)} logged tries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
