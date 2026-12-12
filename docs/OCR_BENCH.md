# OCR bench: reading a prescription without a vision model

Goal: read a prescription photo with OCR (text extraction) plus a deterministic parser, so every result is explainable
and nothing is guessed. The parser (`app/rx/ocr/parse.py`) uses only `data/drugs.csv` (rapidfuzz + metaphone through
`app/rx/matcher.py`), `data/shorthand.json` and `data/lexicon.json` (English, Hindi, Hinglish aliases), and
`app/schedule/patterns.py`. No VLM, no LLM, no network. A field it cannot read stays empty, and a row it is not sure
about comes back `needs_check` with the raw text and the reasons.

How to reproduce:

```
# corpus (synthetic, seeded); Hindi needs libraqm (macOS: brew install fribidi + DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib)
uv run --no-project --python 3.11 --with pillow==13.0.0 python scripts/make_rx_corpus.py
# bench; rapidocr is optional (requirements-ocr-extra.txt), tesseract needs the binary
uv run --no-project --python 3.11 --with-requirements requirements.txt --with rapidocr-onnxruntime==1.4.4 \
    python scripts/ocr_bench.py --write-doc       # --dump CASE_ID prints OCR lines and parsed rows of one case
```

## Results

The corpus is **synthetic and kinder than real life**: 37 cases / 129 medicine rows made by `scripts/make_rx_corpus.py`
(printed lists, clinic-letterhead style like the CityCare sample, shorthand, Hindi instruction lines, two columns,
noisy variants, three PDFs) plus the real-style CityCare sample. "Handwriting" cases use macOS handwriting-style
**fonts** with per-glyph jitter, not real handwriting: there is no open-license handwriting font available offline here,
and real ink on real paper from a phone camera will do worse than any number below. Rows are never tuned to look good:
the failures stay in the table. With 129 rows, one wrong-but-confident row is 0.8%: the safety numbers are counts of a
handful of events, not rates one can rely on.

<!-- bench:start -->
Corpus: 37 synthetic cases, 129 medicine rows (`data/eval/rx_corpus/`). Host: macOS-26.5-arm64-arm-64bit, Python 3.11.13. Tesseract languages used: `eng+hin`.

### Safety: what a caregiver would or would not be asked (percent of truth rows)

| engine | correct, not flagged | correct but flagged | wrong and flagged | **WRONG BUT CONFIDENT** | invented rows (confident) | missed (no row) |
|---|---|---|---|---|---|---|
| pdf_text | 73% (8) | 0% (0) | 0% (0) | **0% (0)** | 0 | 27% (3) |
| tesseract | 52% (67) | 12% (15) | 29% (37) | **1% (1)** | 0 | 7% (9) |
| rapidocr | 55% (71) | 5% (7) | 28% (36) | **3% (4)** | 0 | 9% (11) |
| consensus(tesseract+rapidocr) | 36% (47) | 33% (43) | 30% (39) | **0% (0)** | 0 | 0% (0) |

### Accuracy per field and per row, latency

| engine | cases | name | strength | dose | schedule | food | days | exact row | flagged needs_check | median ms/case | mean ms/case |
|---|---|---|---|---|---|---|---|---|---|---|---|
| pdf_text | 3 | 73% | 73% | 73% | 73% | 73% | 73% | 73% | 0% | 5 | 7 |
| tesseract | 37 | 77% | 81% | 82% | 77% | 87% | 79% | 64% | 40% | 313 | 327 |
| rapidocr | 37 | 76% | 81% | 78% | 70% | 83% | 77% | 60% | 33% | 577 | 513 |
| consensus(tesseract+rapidocr) | 37 | 86% | 91% | 90% | 83% | 96% | 84% | 70% | 64% | 864 | 839 |

### Exact-row accuracy by case category (percent of truth rows; wrong-but-confident count in brackets)

| category | rows | pdf_text | tesseract | rapidocr | consensus(tesseract+rapidocr) |
|---|---|---|---|---|---|
| handwriting_font | 21 | n/a | 24% (0) | 33% (2) | 38% (0) |
| hindi | 9 | n/a | 78% (0) | 0% (0) | 78% (0) |
| letterhead | 12 | n/a | 100% (0) | 83% (0) | 100% (0) |
| noisy | 27 | n/a | 44% (1) | 56% (0) | 52% (0) |
| pdf_scan | 3 | 0% (0) | 100% (0) | 0% (0) | 100% (0) |
| pdf_text | 8 | 100% (0) | 100% (0) | 75% (2) | 100% (0) |
| printed_list | 19 | n/a | 84% (0) | 84% (0) | 84% (0) |
| real_style | 3 | n/a | 0% (0) | 100% (0) | 67% (0) |
| shorthand | 17 | n/a | 71% (0) | 82% (0) | 71% (0) |
| two_column | 10 | n/a | 70% (0) | 70% (0) | 80% (0) |

Skipped engines: `sarvam_parse` (no SARVAM_API_KEY).

`pdf_text` is run only on the three PDF cases (it reads an embedded text layer and nothing else), so its percentages are over those rows only and are not comparable with the image engines.
<!-- bench:end -->

Reading the tables:

- **Wrong but confident** is the dangerous number: the parser returned the row as `ok`, so the caregiver would not be
  asked, and at least one of the six fields (name, strength, dose, schedule, food, days) is wrong. Invented rows are
  confident rows that match no real medicine. A missing dose or duration is not counted here when the row says
  the confirmation flow asks about it (`questions`), because the flow already asks those.
- **Needs_check** rows keep the raw text and the reasons (`brand_not_matched`, `low_confidence:strength`, `sound_alike`,
  `engines_disagree:...`, `orphan_instruction`, `layout_columns`, ...). Sound-alike pairs from `sound_alike.csv` are
  always flagged, which is the project rule, so a correct Pan 40 shows up under "correct but flagged".
- The consensus row runs tesseract and rapidocr and keeps a row `ok` only when both read the same values.
- Tesseract was run with `--psm 6`, languages `eng+hin` (Hindi pack from `tessdata_fast`). RapidOCR's bundled
  recogniser is Chinese+English and cannot read Devanagari, so its Hindi result is mostly a refusal, correctly
  flagged. Latency is warm, single-threaded CPU on a laptop (Apple silicon); a small cloud CPU will be slower.
- `sarvam_parse` (Document AI `parse` text through `SARVAM_API_KEY`) is implemented behind a fake-transport test but was
  **not run**: there is no key here, and the live result shape of `parse` is unverified in this repo.

## Where it fails (from the dumps, not guesses)

- Real or handwriting-like script: tesseract reads a handwriting font poorly (names like "Awmoxteillin 500 wg"); those
  names do not match `drugs.csv`, so they come back `needs_check` with the raw text. rapidocr reads more, and is also
  the engine that produced most of the confident-but-wrong rows (a "30" read as "80", "twice daily" read as "daily").
- A digit misread inside a clean line ("(3 days)" read as "7 days" on a blurred phone photo) is the failure the parser
  cannot detect by itself: the number is a valid duration. Only a second reading (consensus) or a human catches it.
- A medicine whose name line is garbled leaves its instruction line without a head. The parser refuses to attach it
  to the row above when it repeats a field, and returns it as an `orphan_instruction` row, never silently dropped.
  A dropped numbered line is reported in `ParseResult.warnings` ("numbered lines missing: [1]").
- Two columns: handled from box positions (tesseract and rapidocr both give boxes); without boxes the row is flagged
  `layout_columns`.
- Hindi: only the instruction words are Devanagari here; a brand written in Devanagari is not matched (the matcher is
  Latin-script) and is flagged.

## Recommendation

**What stays deterministic (all of it, if this path is used):** brand matching against `drugs.csv`, the pattern /
food / duration / dose vocabulary and their validation (`app/schedule/patterns.py`), header and advice filtering, the
sound-alike rule, the confidence arithmetic (OCR confidence x match score), and the decision to ask. Nothing in this
path can produce a medicine name that is not in `drugs.csv`; a name outside it is returned raw and flagged.

**Defaults**

- Demo with no key (what judges run): `NADI_OCR_ENGINE=tesseract` is viable in the image because the packages are
  installed there; the committed sample prescriptions and fixtures stay the primary demo and are unchanged. The OCR
  path is opt-in (empty default), because the bench numbers do not justify making it the only reader.
- Live: keep `pdf_text` for any PDF with a text layer (exact, 5 ms, no model). For photos, run tesseract first and
  treat its output as a draft: rows that come back `ok` are read back to the caregiver as usual; `needs_check` rows are
  asked. Adding a second engine for consensus raises the flagged share from about 41% to about 63% on this corpus while taking
  confident errors to zero in this sample, which is the right trade for medicines but is the heavy option (see size below).

**Size and apt impact (measured on `python:3.11-slim`, 213 MB):**

| Addition | Image delta | Measured or estimated |
|---|---|---|
| apt `tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin` (`--no-install-recommends`) | +150 MB | measured (363 MB vs 213 MB) |
| pip `pdfplumber` + `pytesseract` (cryptography, pdfminer.six, pypdfium2; Pillow already present) | +57 MB | measured (317 MB vs 260 MB, both with Pillow) |
| pip `rapidocr-onnxruntime` (onnxruntime, opencv, shapely...) | +487 MB, plus `libxcb1` for opencv | measured (700 MB vs 213 MB); the bare import fails on slim without libxcb |
| Full Nadi image | about 768 MB now, so about +207 MB (about 27%) for the default OCR packages | estimate: the sum of the two measured deltas, the full image was not rebuilt for this number |

rapidocr is therefore **not** in `requirements.txt` or the Dockerfile: it is `requirements-ocr-extra.txt`. It reads
handwriting-style text somewhat better and Devanagari not at all, for more than twice the image growth of everything
else combined. A Docker build without the apt line still works: engines report themselves unavailable and tests skip.

**Where a human check is required (always):** any `needs_check` row; every sound-alike name; a letter pattern without a
written dose; a missing duration; any photo of real handwriting (treat every field as unconfirmed); a strength not in
the family list; and anything with a `warnings` entry. The confirmation read-back by voice stays the safety net for
everything the parser calls `ok`, because a clean misread digit cannot be told from a right one.

**What it would take to drop the VLM from the live path**

1. Wire `NADI_OCR_ENGINE` as the live default: it is already read by `app/rx/vision_job.py`, converts the parser's
   rows to the same response shape (`ParseResult.to_response()`), and caps the confidence of flagged fields below the
   flow's 0.8 doubt line so they are asked. It was not run through the live upload route against real photos here.
2. Collect 50-100 real (consented, de-identified) prescription photos with ground truth and run this bench on them.
   The synthetic numbers above only show the plumbing works; handwriting accuracy is the open question and is the
   reason to keep the vision provider as a fallback until the real numbers are known.
3. Decide the acceptable wrong-but-confident rate (it should be zero on the real set) and, if tesseract alone cannot
   meet it, ship the consensus pair (cost: image size and about 3x latency) or add a handwriting-capable recogniser.
4. Add Devanagari brand names to the matcher if Hindi-script prescriptions matter (`drugs.csv` aliases in Devanagari).
5. Keep `sarvam_parse` as the optional text engine behind the key (it is OCR only; the parser still decides), after a
   live check of its result shape.
