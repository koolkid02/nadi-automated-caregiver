"""The eval: every number the deck may quote comes from this one command (EVAL-01..04).

  python scripts/eval.py                       no key, no network: the deterministic checks
  python scripts/eval.py --write data/eval/RESULTS.md
  python scripts/eval.py --live                with a key: the live sections too (costs a few Sarvam calls)
  bash scripts/probes/run.sh scripts/eval.py   the same, inside the image with the repo folders mounted

Exit codes: 0 all deterministic checks pass, 1 a deterministic check failed, 2 --live was asked for without a key.

Every section prints what it measured, its source and n beside the numbers (the honesty rule): the sets are
author-labelled, the Hindi is not native-reviewed, and a score near 100% on them is a regression guard, not an
accuracy claim. The script reads the key only through app.config (never prints or writes it) and never opens the
local secrets file.
"""

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.clock import IST, Clock  # noqa: E402
from app.config import Settings, has_sarvam_key  # noqa: E402
from app.refdata.loader import ReferenceData, get_reference_data  # noqa: E402
from app.rx.utterance import ParseCtx, parse  # noqa: E402

DATA_DIR = ROOT / "data"
EVAL_DIR = DATA_DIR / "eval"
SETUP_UTTERANCES = EVAL_DIR / "setup_utterances.json"

MODE_NO_KEY = "no-key (deterministic checks only; live sections not run)"
MODE_LIVE = "live"
FLOOR_OVERALL = 0.90
FLOOR_SAFETY = 1.0

EXIT_OK, EXIT_FAILED, EXIT_NO_KEY = 0, 1, 2


@dataclass
class Section:
    """One headed block of the report. `ok` False makes the whole run exit 1."""

    title: str
    lines: list[str]
    ok: bool = True


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile: the smallest value with at least p percent of the values at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


# -- EVAL-02, deterministic intents ---------------------------------------------------------------------------------


def load_entries(path: Path = SETUP_UTTERANCES) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["utterances"]


def parse_ctx(ref: ReferenceData, ctx: dict[str, Any]) -> ParseCtx:
    """The same ParseCtx building as tests/test_utterance_eval.py, so the eval and the test agree."""
    return ParseCtx(
        awaiting=ctx["awaiting"],
        lexicon=ref.lexicon,
        intents=ref.intents,
        field=ctx.get("field"),
        reason=ctx.get("reason"),
        options=tuple((o["id"], o["label"]) for o in ctx.get("options", [])),
        current=ctx.get("current", {}),
    )


def _plain(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return tuple(_plain(v) for v in value)
    return value


def matches(parsed: Any, expect: dict[str, Any]) -> bool:
    """The intent must be equal; field, value and option_id are compared where the label gives them."""
    if parsed.intent != expect["intent"]:
        return False
    if "field" in expect and parsed.field != expect["field"]:
        return False
    if "option_id" in expect and parsed.option_id != expect["option_id"]:
        return False
    if "value" in expect and _plain(parsed.value) != _plain(expect["value"]):
        return False
    return True


@dataclass
class IntentResult:
    n: int
    n_en: int
    n_hi: int
    n_safety: int
    acc: float
    acc_en: float
    acc_hi: float
    acc_safety: float
    misses: list[dict[str, Any]] = field(default_factory=list)


def _accuracy(oks: list[bool]) -> float:
    return sum(oks) / len(oks) if oks else 1.0


def run_intents(entries: list[dict[str, Any]], ref: ReferenceData) -> IntentResult:
    """Score the deterministic parser on the labelled set: totals, per language, the safety group and every miss."""
    rows = []
    for entry in entries:
        parsed = parse(entry["text"], parse_ctx(ref, entry["ctx"]))
        rows.append((entry, parsed, matches(parsed, entry["expect"])))
    misses = [
        {"id": e["id"], "text": e["text"], "got": str(p), "expected": e["expect"]} for e, p, ok in rows if not ok
    ]
    en = [ok for e, _p, ok in rows if e["lang"] == "en"]
    hi = [ok for e, _p, ok in rows if e["lang"] == "hi"]
    safety = [ok for e, _p, ok in rows if e["group"] == "safety"]
    return IntentResult(
        n=len(rows),
        n_en=len(en),
        n_hi=len(hi),
        n_safety=len(safety),
        acc=_accuracy([ok for _e, _p, ok in rows]),
        acc_en=_accuracy(en),
        acc_hi=_accuracy(hi),
        acc_safety=_accuracy(safety),
        misses=misses,
    )


def intents_section(result: IntentResult) -> Section:
    ok = result.acc_safety >= FLOOR_SAFETY and result.acc >= FLOOR_OVERALL
    lines = [
        "What this measures: the deterministic phrase parser (no model, no network) on "
        "data/eval/setup_utterances.json, the same file tests/test_utterance_eval.py scores.",
        f"n={result.n} en={result.n_en} hi={result.n_hi} safety={result.n_safety} "
        "(the requirement's 30 utterances is a floor; the real n is printed)",
        f"accuracy overall={result.acc:.3f} en={result.acc_en:.3f} hi={result.acc_hi:.3f} "
        f"safety={result.acc_safety:.3f} (floors: overall {FLOOR_OVERALL:.2f}, safety {FLOOR_SAFETY:.2f})",
        f"misses: {len(result.misses)}",
    ]
    for miss in result.misses:
        lines.append(f"  MISS {miss['id']} {miss['text']!r} got {miss['got']} expected {miss['expected']}")
    lines.append(
        "Honesty: the set was written by the parser's author, the labels were written before the parser ran, the "
        "Hindi is not native-reviewed, and 100% on it is a regression guard and not an accuracy claim."
    )
    return Section("EVAL-02 intents (deterministic)", lines, ok)


# -- the report -----------------------------------------------------------------------------------------------------


def render_report(sections: list[Section], mode: str, date_text: str) -> str:
    """The markdown the terminal and --write share: title, mode and date lines, then one `## title` per section."""
    out = ["# Nadi eval results", f"mode: {mode}", f"date: {date_text}", ""]
    for section in sections:
        out.append(f"## {section.title}")
        out.append("")
        out.extend(section.lines)
        out.append("")
    return "\n".join(out)


def ist_date_text() -> str:
    return Clock().now().astimezone(IST).strftime("%Y-%m-%d %H:%M IST")


def build_sections(ref: ReferenceData, *, skip_tests: bool) -> list[Section]:
    return [intents_section(run_intents(load_entries(), ref))]


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Nadi eval: the numbers the deck may quote.")
    p.add_argument("--live", action="store_true", help="allow network calls (needs SARVAM_API_KEY)")
    p.add_argument("--write", metavar="PATH", default=None, help="also write the report as markdown")
    p.add_argument("--skip-tests", action="store_true", help="skip the pytest-backed schedule and matcher tests")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.live and not has_sarvam_key(Settings()):
        print("The live path is unavailable because the key is not set (SARVAM_API_KEY). Nothing was run or written.")
        return EXIT_NO_KEY
    mode = MODE_LIVE if args.live else MODE_NO_KEY
    ref = get_reference_data(DATA_DIR)
    sections = build_sections(ref, skip_tests=args.skip_tests)
    report = render_report(sections, mode, ist_date_text())
    print("\n".join(report.splitlines()[1:]))  # the terminal starts with the mode line
    if args.write:
        target = Path(args.write)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(report, encoding="utf-8")
    return EXIT_OK if all(section.ok for section in sections) else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
