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
import asyncio
import json
import math
import re
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from os import environ
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.calls.bus import EventBus  # noqa: E402
from app.clock import IST, Clock  # noqa: E402
from app.config import Settings, has_sarvam_key  # noqa: E402
from app.refdata.loader import ReferenceData, get_reference_data  # noqa: E402
from app.providers.registry import build_providers  # noqa: E402
from app.providers.sarvam.client import SarvamClient  # noqa: E402
from app.providers.sarvam.tts import SarvamTTS  # noqa: E402
from app.rx.llm_fallback import propose  # noqa: E402
from app.rx.machine import Ctx, apply_input, finalise_rows, new_session, start  # noqa: E402
from app.rx.matcher import BrandMatcher, normalise_brand  # noqa: E402
from app.rx.demo_walk import DEMO_MEALS, DEMO_NOW  # noqa: E402
from app.rx.model import Input  # noqa: E402
from app.rx.utterance import ParseCtx, parse  # noqa: E402
from app.samples import (  # noqa: E402
    FIELDS,
    SAMPLES,
    MedicineCard,
    cards_from_response,
    image_path,
    load_fixture,
    normalize_fixture,
)
from app.voice import LANG_CODES, VoiceConfig, load_voice_config  # noqa: E402
from app.schedule.patterns import (  # noqa: E402
    parse_dose_count,
    parse_duration,
    parse_food,
    parse_pattern,
    resolve_slots,
)

DATA_DIR = ROOT / "data"
EVAL_DIR = DATA_DIR / "eval"
SETUP_UTTERANCES = EVAL_DIR / "setup_utterances.json"
TRUTH_FILE = EVAL_DIR / "extraction_truth.json"
NEGATIVES_FILE = EVAL_DIR / "matcher_negatives.json"
FALLBACK_FILE = EVAL_DIR / "fallback_utterances.json"

# Hard caps on live calls (threat T-04-04); the script has no retry loops of its own.
VISION_CAP = 3
STT_CAP = 10
TTS_CAP = 6
FALLBACK_CAP = 20
# Made-up identifiers handed to the scrubber, never a real person's: a name and a ten-digit number.
FALLBACK_REDACT = ("Asha Verma", "9876501234")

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


# -- EVAL-01, extraction accuracy before and after caregiver confirmation ---------------------------------------------

STEP_LIMIT = 60
HAND_WRITTEN_SOURCE = (
    "Source: hand-written fixtures (data/samples/fixtures), not Sarvam Document AI output. This measures the "
    "confirmation pipeline on author-written inputs, not the vision model."
)
RECORDED_SOURCE = "Source: recorded Sarvam Document AI output committed in data/samples/fixtures."
LIVE_SOURCE = "Source: live Sarvam Document AI output for the sample photos on this machine."
SOURCE_LINES = {"hand_written": HAND_WRITTEN_SOURCE, "recorded": RECORDED_SOURCE, "live": LIVE_SOURCE}
AFTER_NOTE = (
    "After confirmation: a simulated caregiver answers every question Nadi asks with the paper's value by tap, "
    "which stands for a correct spoken answer. The speech step itself is not measured here."
)


def load_truth(path: Path = TRUTH_FILE) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def pattern_canon(text: Any, dose_count: Any, shorthand: dict[str, Any]) -> tuple[Any, ...] | None:
    """The dose slots a written pattern resolves to; ("SOS",) for as-needed; None when it cannot be read."""
    if _blank(text):
        return None
    parsed = parse_pattern(str(text), shorthand)
    if parsed.status == "sos":
        return ("SOS",)
    if parsed.status != "ok":
        return None
    count = parse_dose_count(dose_count)
    try:
        return tuple((meal, float(n)) for meal, n in resolve_slots(parsed, count if count is not None else 1.0))
    except ValueError:
        return None


def canon(name: str, value: Any, shorthand: dict[str, Any], dose_count: Any = 1) -> Any:
    """A value reduced to what the comparison rules look at; None when it is empty or unreadable.

    brand by the normalised name; strength by the number in it; form lowercase; dose_count as a number; pattern by the
    dose slots it resolves to (SOS by flag); food AC, PC (a "none" counts as no value); duration as whole days or
    "ongoing".
    """
    if _blank(value):
        return None
    if name == "brand":
        return normalise_brand(str(value))[0] or None
    if name == "strength":
        found = re.search(r"\d+(?:\.\d+)?", str(value))
        return float(found.group()) if found else None
    if name == "form":
        return str(value).strip().lower()
    if name == "dose_count":
        return parse_dose_count(value)
    if name == "pattern":
        return pattern_canon(value, dose_count, shorthand)
    if name == "food":
        food = parse_food(str(value), shorthand)
        return food if food in ("AC", "PC") else None
    if name == "duration_days":
        return parse_duration(value, shorthand)
    return None


def canon_card(card: MedicineCard, shorthand: dict[str, Any]) -> dict[str, Any]:
    """The values the extraction produced for one medicine, by field."""
    raw = {name: card.fields[name].value if name in card.fields else None for name in FIELDS}
    dose = raw["dose_count"]
    return {name: canon(name, raw[name], shorthand, dose if not _blank(dose) else 1) for name in FIELDS}


def canon_row(row: dict[str, Any]) -> dict[str, Any]:
    """The values the confirmed plan holds for one medicine (a finalise_rows row), by field."""
    slots = json.loads(row["slots_json"])
    return {
        "brand": normalise_brand(str(row["brand"]))[0] or None,
        "strength": canon("strength", row["strength"], {}),
        "form": canon("form", row["form"], {}),
        "dose_count": parse_dose_count(row["dose_count"]),
        "pattern": ("SOS",) if row["is_sos"] else tuple((meal, float(n)) for meal, n in slots) or None,
        "food": row["food"] if row["food"] in ("AC", "PC") else None,
        "duration_days": "ongoing" if row["ongoing"] else row["duration_days"],
    }


def canon_truth(med: dict[str, Any], shorthand: dict[str, Any]) -> dict[str, Any]:
    return {name: canon(name, med.get(name), shorthand, med.get("dose_count") or 1) for name in FIELDS}


@dataclass
class SampleInput:
    """One sample to score: its extracted cards and where they came from ("hand_written", "recorded" or "live")."""

    sample_id: str
    cards: list[MedicineCard]
    kind: str


@dataclass
class ExtractionResult:
    source_kinds: list[str]
    before: dict[str, list[int]]  # field -> [correct, total]
    after: dict[str, list[int]]
    questions: dict[str, int]  # sample id -> number of questions asked
    not_written: int = 0  # truth fields the paper does not state
    shown_anyway: list[str] = field(default_factory=list)  # a value present where the paper has none (after)
    shown_before: int = 0
    silent_errors: list[str] = field(default_factory=list)  # wrong before and never asked about
    not_offered: list[str] = field(default_factory=list)  # a question whose truth was not among the options
    problems: list[str] = field(default_factory=list)

    @property
    def totals(self) -> tuple[int, int, int]:
        """(before correct, after correct, total)"""
        return (
            sum(c for c, _t in self.before.values()),
            sum(c for c, _t in self.after.values()),
            sum(t for _c, t in self.before.values()),
        )


def _answer(aw: Any, truth: dict[str, Any], shorthand: dict[str, Any]) -> tuple[str, bool]:
    """The tap the simulated caregiver gives and whether the paper's value was among the options."""
    ids = [o.id for o in aw.options]
    if aw.kind == "confirm":
        return ("correct" if "correct" in ids else "keep"), True
    if aw.kind == "brand_free":
        return "keep", True
    name = aw.field if aw.kind == "field" else "duration_days" if aw.kind == "duration" else None
    target = truth.get(name) if name else None
    if name is not None and target is not None:
        for option_id in ids:
            _prefix, _sep, suffix = option_id.partition(":")
            if suffix and suffix != "__none__" and canon(name, suffix, shorthand) == target:
                return option_id, True
    return ids[0], False


def _asked(aw: Any) -> tuple[str, ...]:
    """The fields a question covers: its own field, or every field for a whole-medicine question."""
    if aw.kind == "field":
        return (aw.field,)
    if aw.kind == "duration":
        return ("duration_days",)
    if aw.kind == "brand_free":
        return ("brand",)
    return FIELDS


def make_ctx(ref: ReferenceData) -> Ctx:
    return Ctx(ref=ref, matcher=BrandMatcher(ref), now=DEMO_NOW, meals=dict(DEMO_MEALS))


def score_extraction(samples: list[SampleInput], truth: dict[str, Any], ref: ReferenceData) -> ExtractionResult:
    """Score extracted cards against the paper truth per field, before and after a simulated caregiver answers.

    The session is the product path (chat mode: only doubtful items are asked, confident ones are accepted as read).
    """
    ctx, shorthand = make_ctx(ref), ref.shorthand
    result = ExtractionResult(
        source_kinds=sorted({s.kind for s in samples}),
        before={name: [0, 0] for name in FIELDS},
        after={name: [0, 0] for name in FIELDS},
        questions={},
    )
    for sample in samples:
        paper = [canon_truth(m, shorthand) for m in truth["samples"][sample.sample_id]["medicines"]]
        session = new_session(
            prescription_id=f"eval-{sample.sample_id}",
            lang="en",
            source="sample",
            sample_id=sample.sample_id,
            provenance_kind="live" if sample.kind == "live" else "recorded" if sample.kind == "recorded" else "hand_written",
            provenance_line=sample.kind,
            cards=sample.cards,
            ctx=ctx,
            mode="chat",
        )
        before = [canon_card(card, shorthand) for card in sample.cards]
        asked: dict[str, set[str]] = {}
        questions, after_rows = 0, None
        try:
            session, turn = start(session, ctx)
            for _ in range(STEP_LIMIT):
                if turn.status == "summary":
                    break
                aw = turn.awaiting
                index = int(str(aw.medicine_id).lstrip("m")) - 1
                truth_med = paper[index] if 0 <= index < len(paper) else {}
                option, offered = _answer(aw, truth_med, shorthand)
                asked.setdefault(str(aw.medicine_id), set()).update(_asked(aw))
                questions += 1
                if not offered and aw.kind in ("field", "duration"):
                    result.not_offered.append(f"{sample.sample_id} {aw.medicine_id} {aw.field or 'duration_days'}")
                session, turn = apply_input(
                    session, Input(type="choice", value=option, medicine_id=aw.medicine_id, source="tap"), ctx
                )
            else:
                raise RuntimeError("the walk never reached the summary")
            after_rows = [canon_row(r) for r in finalise_rows(session, ctx)]
        except Exception as exc:  # a live card the walk cannot finish is reported, never hidden
            result.problems.append(f"{sample.sample_id}: the walk did not finish ({type(exc).__name__}: {exc})")
        result.questions[sample.sample_id] = questions
        if len(sample.cards) != len(paper):
            result.problems.append(f"{sample.sample_id}: {len(sample.cards)} medicines read, {len(paper)} on the paper")
        for index, truth_c in enumerate(paper):
            got_before = before[index] if index < len(before) else {}
            got_after = (after_rows[index] if after_rows is not None and index < len(after_rows) else {})
            for name in FIELDS:
                want = truth_c[name]
                label = f"{sample.sample_id} m{index + 1} {name}"
                if want is None:
                    result.not_written += 1
                    if got_before.get(name) is not None:
                        result.shown_before += 1
                    if got_after.get(name) is not None:
                        result.shown_anyway.append(label)
                    continue
                result.before[name][1] += 1
                result.after[name][1] += 1
                ok_before = got_before.get(name) == want
                result.before[name][0] += ok_before
                result.after[name][0] += got_after.get(name) == want
                covered = f"m{index + 1}" in asked and name in asked[f"m{index + 1}"]
                if not ok_before and not covered:
                    result.silent_errors.append(label)
    return result


def fixture_samples(data_dir: Path = DATA_DIR) -> list[SampleInput]:
    """The committed fixtures as extracted cards, each labelled by its own provenance kind."""
    samples = []
    for sample_id, _label in SAMPLES:
        fixture = load_fixture(data_dir, sample_id)
        if fixture is None:
            continue
        view = normalize_fixture(fixture, sample_id)
        if view.status != "ok" or view.provenance is None:
            continue
        samples.append(SampleInput(sample_id, view.medicines, "recorded" if view.provenance.kind == "recorded" else "hand_written"))
    return samples


def _pct(correct: int, total: int) -> str:
    return f"{correct}/{total} ({100 * correct / total:.0f}%)" if total else "0/0"


def extraction_section(result: ExtractionResult, *, title: str = "EVAL-01 extraction accuracy before and after confirmation") -> Section:
    before_c, after_c, total = result.totals
    lines = [SOURCE_LINES.get(kind, kind) for kind in result.source_kinds] or ["Source: none (no samples were scored)."]
    lines += [
        "What this measures: each field of each medicine, read against the written truth in "
        "data/eval/extraction_truth.json (written from data/samples/SAMPLE_SCRIPTS.md, not from the fixtures).",
        AFTER_NOTE,
        "",
        "| field | before | after |",
        "|-------|--------|-------|",
    ]
    for name in FIELDS:
        lines.append(f"| {name} | {_pct(*result.before[name])} | {_pct(*result.after[name])} |")
    lines += [
        f"| overall | {_pct(before_c, total)} | {_pct(after_c, total)} |",
        "",
        "questions asked per sample: " + ", ".join(f"{k} {v}" for k, v in result.questions.items()),
        f"wrong and never asked (silent errors): {len(result.silent_errors)}"
        + (": " + ", ".join(result.silent_errors) if result.silent_errors else ""),
        f"truth not offered as an option: {len(result.not_offered)}"
        + (": " + ", ".join(result.not_offered) if result.not_offered else ""),
        f"not written on the paper: {result.not_written} fields; a value was extracted anyway: {result.shown_before}; "
        f"a value is still shown after confirmation: {len(result.shown_anyway)}"
        + (": " + ", ".join(result.shown_anyway) if result.shown_anyway else ""),
    ]
    lines += [f"problem: {p}" for p in result.problems]
    ok = total > 0 and not result.problems
    return Section(title, lines, ok)


# -- EVAL-03, the drug matcher negative set ---------------------------------------------------------------------------


def load_negatives(path: Path = NEGATIVES_FILE) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _fraction(k: int, n: int) -> str:
    return f"{k}/{n}"


def matcher_checks(ref: ReferenceData, negatives: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(lines, failures): negatives and generic names as k/k, the never-exact misspelling, sound-alike pairs both ways."""
    matcher = BrandMatcher(ref)
    failures: list[str] = []
    lines: list[str] = []
    for key, label in (("brands_not_on_the_list", "brands not on the list"), ("generic_names", "generic names")):
        names = negatives[key]
        passed = 0
        for name in names:
            m = matcher.match(name)
            if m.tier == "none" and m.candidates == ():
                passed += 1
            else:
                failures.append(f"{name!r} came back {m.tier} {m.candidates}")
        lines.append(f"{label}: {_fraction(passed, len(names))} come back tier none with no candidate")
    never = negatives["never_exact"]
    passed = sum(matcher.match(name).tier != "exact" for name in never)
    failures += [f"{name!r} was matched exactly" for name in never if matcher.match(name).tier == "exact"]
    lines.append(f"misspelling never matched exactly ({', '.join(never)}): {_fraction(passed, len(never))}")
    sides, reported = 0, 0
    for pair in ref.sound_alike:  # the same family keys tests/test_matcher.py uses
        a, b = normalise_brand(pair.brand_a)[0], normalise_brand(pair.brand_b)[0]
        for mine, other, mine_name in ((a, b, pair.brand_a), (b, a, pair.brand_b)):
            sides += 1
            if other in matcher.partners(mine):
                reported += 1
            else:
                failures.append(f"{mine_name} does not report its sound-alike partner")
    lines.append(
        f"sound-alike pairs in data/sound_alike.csv reported from both sides: {_fraction(reported, sides)} "
        f"({len(ref.sound_alike)} pairs)"
    )
    return lines, failures


# -- pytest-backed lines --------------------------------------------------------------------------------------------

SCHEDULE_TESTS = ["tests/test_schedule_engine.py", "tests/test_patterns.py"]
MATCHER_TESTS = ["tests/test_matcher.py"]
PYTEST_TIMEOUT_SECONDS = 600
_COUNT = re.compile(r"(\d+) (passed|failed|errors?)")
_IN_SECONDS = re.compile(r"\bin ([\d.]+)s\b")


@dataclass
class TestRun:
    __test__ = False  # not a pytest class

    passed: int = 0
    failed: int = 0
    seconds: float = 0.0
    parsed: bool = False
    returncode: int = 0

    @property
    def ok(self) -> bool:
        return self.parsed and self.returncode == 0 and self.failed == 0 and self.passed > 0


def parse_pytest_summary(text: str) -> TestRun:
    """Read the last pytest summary line ("2 failed, 354 passed in 4s"); text with no summary is unparsed."""
    for line in reversed(text.splitlines()):
        seconds, counts = _IN_SECONDS.search(line), _COUNT.findall(line)
        if seconds and counts:
            run = TestRun(parsed=True, seconds=float(seconds.group(1)))
            for number, kind in counts:
                if kind == "passed":
                    run.passed += int(number)
                else:
                    run.failed += int(number)
            return run
    return TestRun()


def run_pytest(paths: list[str]) -> TestRun:
    """Run pytest on `paths` in a subprocess with no key in its environment (so no test can reach the network)."""
    env = {**environ, "SARVAM_API_KEY": "", "NADI_SCHEDULER_ENABLED": "false"}
    started = time.perf_counter()
    try:
        done = subprocess.run(
            [sys.executable, "-m", "pytest", *paths],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=PYTEST_TIMEOUT_SECONDS, check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return TestRun(parsed=False, returncode=1, seconds=time.perf_counter() - started)
    run = parse_pytest_summary(done.stdout + "\n" + done.stderr)
    run.returncode = done.returncode
    if run.parsed and run.seconds == 0.0:
        run.seconds = time.perf_counter() - started
    return run


def _test_line(label: str, run: TestRun) -> str:
    if not run.parsed:
        return f"{label}: FAILED, the pytest summary could not be read"
    return f"{label}: passed {run.passed}, failed {run.failed}, {run.seconds:.1f} s" + ("" if run.ok else " (FAILED)")


def tests_section(skip: bool, runner: Callable[[list[str]], TestRun] = run_pytest) -> Section:
    title = "EVAL-03 schedule tests"
    if skip:
        return Section(title, ["tests/test_schedule_engine.py, tests/test_patterns.py: not run (--skip-tests)"])
    run = runner(SCHEDULE_TESTS)
    return Section(title, [_test_line("tests/test_schedule_engine.py + tests/test_patterns.py", run)], run.ok)


def matcher_section(
    ref: ReferenceData, negatives: dict[str, Any], skip: bool, runner: Callable[[list[str]], TestRun] = run_pytest
) -> Section:
    lines = [
        "What this measures: BrandMatcher against drugs.csv. A name that is not on the list must never be matched to "
        "a medicine, and every sound-alike pair must be reported from both sides so Nadi always confirms it."
    ]
    check_lines, failures = matcher_checks(ref, negatives)
    lines += check_lines
    ok = not failures
    lines += [f"FAILED: {f}" for f in failures]
    if skip:
        lines.append("tests/test_matcher.py: not run (--skip-tests)")
    else:
        run = runner(MATCHER_TESTS)
        lines.append(_test_line("tests/test_matcher.py", run))
        ok = ok and run.ok
    return Section("EVAL-03 drug matcher negative set", lines, ok)


# -- EVAL-02 LLM fallback and EVAL-04 latency (live only) ---------------------------------------------------------------

NOT_RUN_REASON = "needs --live and a key"
FALLBACK_TITLE = "EVAL-02 intents (LLM fallback)"
LATENCY_TITLE = "EVAL-04 latency (live path)"
STT_NOTE = (
    "STT is timed on committed Bulbul clips from data/audio: synthetic speech, not a human voice, so the latency is "
    "real but says nothing about recognition accuracy."
)


def load_fallback_entries(path: Path = FALLBACK_FILE) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["utterances"]


class TimedLLM:
    """Wraps the live LLM provider: times each successful call and counts the ones that raised, then lets them propagate."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.durations_ms: list[float] = []
        self.failures = 0

    async def classify_json(self, **kwargs: Any) -> Any:
        started = time.perf_counter()
        try:
            value = await self._inner.classify_json(**kwargs)
        except BaseException:
            self.failures += 1
            raise
        self.durations_ms.append((time.perf_counter() - started) * 1000)  # successful calls only
        return value


@dataclass
class FallbackResult:
    n: int = 0
    correct: int = 0
    wrong: int = 0
    not_understood: int = 0
    invented: int = 0
    call_failed: int = 0
    durations_ms: list[float] = field(default_factory=list)  # successful model calls only
    failures: int = 0
    details: list[str] = field(default_factory=list)


async def run_fallback(
    llm: Any, entries: list[dict[str, Any]], ref: ReferenceData, *, cap: int = FALLBACK_CAP
) -> FallbackResult:
    """Score the LLM fallback on utterances the deterministic parser does not understand, one call per entry.

    Each entry is scored once: correct (the proposal equals the label), wrong (a different proposal), not understood
    (no proposal where the label is an edit), invented (a proposal where the label is unclear) or call failed (the
    provider raised). The reducer's own recheck and the read-back-for-a-yes step are covered by
    tests/test_llm_fallback.py, so the check here accepts every proposal.
    """
    timed = TimedLLM(llm)
    result = FallbackResult()
    for entry in entries[: max(0, min(cap, FALLBACK_CAP))]:
        failures_before = timed.failures
        proposal = await propose(
            timed,  # type: ignore[arg-type]
            utterance=entry["text"],
            awaiting=parse_ctx(ref, entry["ctx"]),
            medicine=None,
            redact=list(FALLBACK_REDACT),
            validate=lambda _parsed: True,
        )
        result.n += 1
        label = entry["expect"]
        if timed.failures > failures_before:
            result.call_failed += 1
        elif label["intent"] == "unclear":
            if proposal is None:
                result.correct += 1
            else:
                result.invented += 1
                result.details.append(f"invented {entry['id']} {entry['text']!r} -> {proposal}")
        elif proposal is None:
            result.not_understood += 1
            result.details.append(f"not understood {entry['id']} {entry['text']!r}")
        elif matches(proposal, label):
            result.correct += 1
        else:
            result.wrong += 1
            result.details.append(f"wrong {entry['id']} {entry['text']!r} -> {proposal} expected {label}")
    result.durations_ms = list(timed.durations_ms)
    result.failures = timed.failures
    return result


def fallback_section(result: FallbackResult | None, ready: int) -> Section:
    if result is None:
        return Section(
            FALLBACK_TITLE,
            [
                f"not run: {NOT_RUN_REASON}. {ready} labelled utterances are ready in "
                "data/eval/fallback_utterances.json; the deterministic parser scores 0 on them by construction."
            ],
        )
    lines = [
        "What this measures: the Sarvam-105B fallback (through the PII scrubber) on data/eval/fallback_utterances.json, "
        "utterances the deterministic parser does not understand. The set is author-written, the Hindi is not "
        "native-reviewed, and the labels were written before any run.",
        f"n={result.n} correct={result.correct} wrong={result.wrong} not understood={result.not_understood} "
        f"invented={result.invented} call failed={result.call_failed}",
        "invented = a proposal where the right reading is unclear; wrong = a proposal that differs from the label.",
        "A proposal is only ever applied as a pending edit that the caregiver must confirm; the reducer recheck and the "
        "read-back are covered by tests/test_llm_fallback.py, not re-run here.",
    ]
    lines += [f"  {d}" for d in result.details]
    return Section(FALLBACK_TITLE, lines)


@dataclass
class StageStat:
    n: int = 0
    ok: int = 0
    failed: int = 0
    durations_ms: list[float] = field(default_factory=list)  # successful calls only


@dataclass
class LatencyResult:
    stages: dict[str, StageStat]
    live_extraction: ExtractionResult | None = None
    notes: list[str] = field(default_factory=list)


async def _timed(stat: StageStat, call: Awaitable[Any]) -> Any:
    """Await one call, recording it in `stat`; None when it failed (a failed call is a row, never a crash)."""
    started = time.perf_counter()
    stat.n += 1
    try:
        value = await call
    except Exception:
        stat.failed += 1
        return None
    if value is None:
        stat.failed += 1
        return None
    stat.ok += 1
    stat.durations_ms.append((time.perf_counter() - started) * 1000)
    return value


def pick_clips(manifest: dict[str, Any], audio_dir: Path, cap: int = STT_CAP) -> list[tuple[str, str, Path]]:
    """The shortest committed English and Hindi lines that have a file: (key, language, path), alternating."""
    by_lang: dict[str, list[tuple[int, str, Path]]] = {"en": [], "hi": []}
    for key, entry in manifest.items():
        lang, text = entry.get("lang"), str(entry.get("text", ""))
        path = audio_dir / f"{key}.mp3"
        if lang in by_lang and path.is_file() and "{" not in text:
            by_lang[lang].append((len(text), key, path))
    chosen: list[tuple[str, str, Path]] = []
    queues = {lang: sorted(items) for lang, items in by_lang.items()}
    while len(chosen) < cap and any(queues.values()):
        for lang in ("en", "hi"):
            if queues[lang] and len(chosen) < cap:
                _length, key, path = queues[lang].pop(0)
                chosen.append((key, lang, path))
    return chosen


def pick_phrases(manifest: dict[str, Any], cap: int = TTS_CAP) -> list[tuple[str, str]]:
    """The shortest committed lines with no brace, English and Hindi alternating: (text, language)."""
    by_lang: dict[str, list[tuple[int, str]]] = {"en": [], "hi": []}
    for entry in manifest.values():
        lang, text = entry.get("lang"), str(entry.get("text", ""))
        if lang in by_lang and "{" not in text and "}" not in text:
            by_lang[lang].append((len(text), text))
    queues = {lang: sorted(set(items)) for lang, items in by_lang.items()}
    chosen: list[tuple[str, str]] = []
    while len(chosen) < cap and any(queues.values()):
        for lang in ("en", "hi"):
            if queues[lang] and len(chosen) < cap:
                chosen.append((queues[lang].pop(0)[1], lang))
    return chosen


def make_tts_synth(settings: Settings, voice: VoiceConfig | None) -> Callable[[str, str], Awaitable[bytes]]:
    """One direct Bulbul synthesis with the pinned voice, no cache write; the client lives for that call only."""

    async def synth(text: str, lang: str) -> bytes:
        if voice is None:
            raise RuntimeError("voice.json could not be read")
        async with SarvamClient(settings.sarvam_api_key.strip()) as client:
            return await SarvamTTS(client).synthesize(
                text, lang_code=LANG_CODES[lang], speaker=voice.speakers[lang], model=voice.model,
                pace=voice.pace, codec=voice.codec,
            )  # fmt: skip

    return synth


async def run_latency(
    providers: Any,
    ref: ReferenceData,
    llm_durations_ms: list[float],
    llm_failures: int,
    *,
    tts_synth: Callable[[str, str], Awaitable[bytes]],
    data_dir: Path = DATA_DIR,
) -> LatencyResult:
    """Time vision, stt, llm and tts on the live path, within the caps; score the live photo output when there is one."""
    stages = {name: StageStat() for name in ("vision", "stt", "llm", "tts")}
    notes: list[str] = []
    live_samples: list[SampleInput] = []
    photos = [sid for sid, _label in SAMPLES if image_path(data_dir, sid).is_file()][:VISION_CAP]
    for sample_id in photos:
        image = image_path(data_dir, sample_id).read_bytes()
        response = await _timed(stages["vision"], providers.vision.extract(image_bytes=image))
        cards = cards_from_response(response) if response is not None else []
        if cards:
            live_samples.append(SampleInput(sample_id, cards, "live"))
    audio_dir = data_dir / "audio"
    manifest_file = audio_dir / "manifest.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.is_file() else {}
    for key, lang, path in pick_clips(manifest, audio_dir):
        await _timed(
            stages["stt"],
            providers.stt.transcribe(
                path.read_bytes(), file_name=f"{key}.mp3", content_type="audio/mpeg", language_code=LANG_CODES[lang]
            ),
        )
    for text, lang in pick_phrases(manifest):
        await _timed(stages["tts"], tts_synth(text, lang))
    llm = stages["llm"]
    llm.ok, llm.failed = len(llm_durations_ms), llm_failures
    llm.n = llm.ok + llm.failed
    llm.durations_ms = list(llm_durations_ms)
    if not photos:
        notes.append("vision: not measured: no sample photos on this machine (data/samples/<id>.jpg)")
    extraction = score_extraction(live_samples, load_truth(), ref) if live_samples else None
    if photos and extraction is None:
        notes.append("vision: every extraction failed, so there is no live accuracy to print")
    return LatencyResult(stages, extraction, notes)


def latency_section(result: LatencyResult | None) -> Section:
    if result is None:
        return Section(LATENCY_TITLE, [f"not run: {NOT_RUN_REASON}."])
    lines = [
        "What this measures: wall-clock time of one call per stage on the live path, one after another from this "
        "machine (the Sarvam network is included). p50 and p95 are over successful calls (nearest rank); with n under "
        f"20, p95 is the slowest call. {STT_NOTE}",
        "",
        "| stage | n | ok | failed | p50 ms | p95 ms |",
        "|-------|---|----|--------|--------|--------|",
    ]
    for name, stat in result.stages.items():
        p50, p95 = percentile(stat.durations_ms, 50), percentile(stat.durations_ms, 95)
        lines.append(
            f"| {name} | {stat.n} | {stat.ok} | {stat.failed} | "
            f"{'-' if p50 is None else round(p50)} | {'-' if p95 is None else round(p95)} |"
        )
    lines += result.notes
    if result.live_extraction is not None:
        lines += ["", "Live photo accuracy (same scorer as EVAL-01):"]
        lines += extraction_section(result.live_extraction).lines
    return Section(LATENCY_TITLE, lines)


async def run_live(
    providers: Any, ref: ReferenceData, tts_synth: Callable[[str, str], Awaitable[bytes]]
) -> tuple[FallbackResult, LatencyResult]:
    fallback = await run_fallback(providers.llm, load_fallback_entries(), ref)
    latency = await run_latency(providers, ref, fallback.durations_ms, fallback.failures, tts_synth=tts_synth)
    return fallback, latency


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


def build_sections(
    ref: ReferenceData,
    *,
    skip_tests: bool,
    fallback: FallbackResult | None = None,
    latency: LatencyResult | None = None,
) -> list[Section]:
    extraction = score_extraction(fixture_samples(), load_truth(), ref)
    return [
        extraction_section(extraction),
        intents_section(run_intents(load_entries(), ref)),
        fallback_section(fallback, len(load_fallback_entries())),
        tests_section(skip_tests),
        matcher_section(ref, load_negatives(), skip_tests),
        latency_section(latency),
    ]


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
    fallback = latency = None
    if args.live:  # the only place a provider is built
        settings = Settings()
        providers = build_providers(settings, EventBus())
        try:
            voice: VoiceConfig | None = load_voice_config(DATA_DIR)
        except (OSError, ValueError):
            voice = None
        fallback, latency = asyncio.run(run_live(providers, ref, make_tts_synth(settings, voice)))
    sections = build_sections(ref, skip_tests=args.skip_tests, fallback=fallback, latency=latency)
    report = render_report(sections, mode, ist_date_text())
    print("\n".join(report.splitlines()[1:]))  # the terminal starts with the mode line
    if args.write:
        target = Path(args.write)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(report, encoding="utf-8")
    return EXIT_OK if all(section.ok for section in sections) else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
