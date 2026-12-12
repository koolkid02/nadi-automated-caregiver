"""OCR bench: every available engine x every corpus case -> per-field accuracy, needs_check vs wrong-but-confident, latency.

    uv run --no-project --python 3.11 --with-requirements requirements.txt --with-requirements requirements-dev.txt \
        python scripts/ocr_bench.py [--engines tesseract,rapidocr] [--dump CASE_ID] [--write-doc]

--write-doc rewrites the block between <!-- bench:start --> and <!-- bench:end --> in docs/OCR_BENCH.md (the
recommendation text outside the markers is written by hand and never touched). Engines whose binary, package
or key is missing are listed as skipped, never failed. Set TESSDATA_PREFIX to use a private tessdata folder.
"""

from __future__ import annotations

import argparse
import platform
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.refdata.loader import load_reference_data  # noqa: E402
from app.rx.ocr import ENGINE_CLASSES, OcrUnavailable, get_engine  # noqa: E402
from app.rx.ocr.bench import SCORED, Tally, applicable, load_corpus, run_engine_on_case  # noqa: E402
from app.rx.ocr import consensus  # noqa: E402
from app.rx.ocr.parse import RxParser  # noqa: E402

CORPUS = ROOT / "data" / "eval" / "rx_corpus"
DOC = ROOT / "docs" / "OCR_BENCH.md"
START, END = "<!-- bench:start -->", "<!-- bench:end -->"


def fmt(n: float) -> str:
    return f"{n:.0f}%"


def render(tallies: dict[str, Tally], by_cat: dict[str, dict[str, Tally]], skipped: dict[str, str], cases: list[dict], langs: str) -> str:
    rows = sum(len(c["medicines"]) for c in cases)
    out = [f"Corpus: {len(cases)} synthetic cases, {rows} medicine rows (`data/eval/rx_corpus/`). Host: {platform.platform()}, Python {platform.python_version()}. Tesseract languages used: `{langs or 'n/a'}`.", ""]
    out.append("### Safety: what a caregiver would or would not be asked (percent of truth rows)")
    out.append("")
    out.append("| engine | correct, not flagged | correct but flagged | wrong and flagged | **WRONG BUT CONFIDENT** | invented rows (confident) | missed (no row) |")
    out.append("|---|---|---|---|---|---|---|")
    for name, t in tallies.items():
        out.append(f"| {name} | {fmt(t.pct(t.exact_ok))} ({t.exact_ok}) | {fmt(t.pct(t.exact_flagged))} ({t.exact_flagged}) | {fmt(t.pct(t.wrong_flagged))} ({t.wrong_flagged}) | **{fmt(t.pct(t.wrong_confident))} ({t.wrong_confident})** | {t.spurious_ok} | {fmt(t.pct(t.missed))} ({t.missed}) |")
    out.append("")
    out.append("### Accuracy per field and per row, latency")
    out.append("")
    out.append("| engine | cases | " + " | ".join(SCORED) + " | exact row | flagged needs_check | median ms/case | mean ms/case |")
    out.append("|---|---|" + "---|" * (len(SCORED) + 4))
    for name, t in tallies.items():
        cells = " | ".join(fmt(t.pct(t.field_ok[k])) for k in SCORED)
        flagged = t.exact_flagged + t.wrong_flagged
        out.append(f"| {name} | {t.cases} | {cells} | {fmt(t.pct(t.exact))} | {fmt(t.pct(flagged))} | {statistics.median(t.ms):.0f} | {statistics.mean(t.ms):.0f} |")
    out.append("")
    out.append("### Exact-row accuracy by case category (percent of truth rows; wrong-but-confident count in brackets)")
    out.append("")
    cats = sorted({c["category"] for c in cases})
    out.append("| category | rows | " + " | ".join(tallies) + " |")
    out.append("|---|---|" + "---|" * len(tallies))
    for cat in cats:
        n = sum(len(c["medicines"]) for c in cases if c["category"] == cat)
        cells = []
        for name in tallies:
            t = by_cat.get(name, {}).get(cat)
            cells.append(f"{fmt(t.pct(t.exact))} ({t.dangerous})" if t and t.truth_rows else "n/a")
        out.append(f"| {cat} | {n} | " + " | ".join(cells) + " |")
    out.append("")
    if skipped:
        out.append("Skipped engines: " + "; ".join(f"`{k}` ({v})" for k, v in skipped.items()) + ".")
        out.append("")
    out.append("`pdf_text` is run only on the three PDF cases (it reads an embedded text layer and nothing else), so its percentages are over those rows only and are not comparable with the image engines.")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", default="")
    ap.add_argument("--dump", default="", help="print the OCR lines and parsed rows of this case id")
    ap.add_argument("--write-doc", action="store_true")
    args = ap.parse_args()
    ref = load_reference_data(ROOT / "data")
    parser = RxParser(ref)
    cases = load_corpus(CORPUS)
    wanted = [n for n in args.engines.split(",") if n] or list(ENGINE_CLASSES)
    tallies: dict[str, Tally] = {}
    by_cat: dict[str, dict[str, Tally]] = {}
    skipped: dict[str, str] = {}
    langs = ""
    for name in wanted:
        engine = get_engine(name)
        ok, why = engine.available()
        if not ok:
            skipped[name] = why
            continue
        if name == "tesseract":
            langs = engine.languages()  # type: ignore[attr-defined]
        first = next((c for c in cases if applicable(engine, c)), None)
        if first is not None:
            try:
                run_engine_on_case(engine, parser, first)  # warm-up: model load is not per-case latency
            except OcrUnavailable as exc:
                skipped[name] = str(exc)
                continue
        tally = Tally()
        for case in cases:
            if not applicable(engine, case):
                continue
            ocr, result, ms = run_engine_on_case(engine, parser, case)
            tally.add_case(case["medicines"], result, ref, ms)
            cat = by_cat.setdefault(name, {}).setdefault(case["category"], Tally())
            cat.add_case(case["medicines"], result, ref, ms)
            if args.dump and case["id"] == args.dump:
                print(f"--- {name} / {case['id']} ({ms} ms)")
                for line in ocr.lines:
                    print(f"  [{line.conf:.2f}] {line.text}")
                for row in result.rows:
                    print("  ROW", row.status, row.reasons, {k: f.value for k, f in row.fields.items() if f.value is not None})
        tallies[name] = tally
    pair = [n for n in ("tesseract", "rapidocr") if n in tallies]
    if len(pair) == 2 and not args.engines:
        a, b = get_engine(pair[0]), get_engine(pair[1])
        name = f"consensus({pair[0]}+{pair[1]})"
        tally = Tally()
        for case in cases:
            if not applicable(a, case):
                continue
            _oa, ra, msa = run_engine_on_case(a, parser, case)
            _ob, rb, msb = run_engine_on_case(b, parser, case)
            merged = consensus.merge(ra, rb)
            tally.add_case(case["medicines"], merged, ref, msa + msb)
            by_cat.setdefault(name, {}).setdefault(case["category"], Tally()).add_case(case["medicines"], merged, ref, msa + msb)
        tallies[name] = tally
    text = render(tallies, by_cat, skipped, cases, langs)
    print(text)
    if args.write_doc:
        DOC.parent.mkdir(exist_ok=True)
        body = DOC.read_text(encoding="utf-8") if DOC.exists() else f"# OCR bench\n\n{START}\n{END}\n"
        head, _, rest = body.partition(START)
        _, _, tail = rest.partition(END)
        DOC.write_text(f"{head}{START}\n{text}\n{END}{tail}", encoding="utf-8")
        print(f"\nwrote {DOC}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
