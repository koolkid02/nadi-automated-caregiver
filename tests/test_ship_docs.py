"""The ship documents are checked against the code: variables, honest limits, claim evidence, Dockerfile copy rules.

Runs inside the image (the Dockerfile copies README.md, CLAIMS.md, .env.example and docker-compose.yml there).
"""

import re
from pathlib import Path

import pytest

from app.config import Settings

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
CLAIMS = (ROOT / "CLAIMS.md").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")
COMPOSE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8") if (ROOT / "Dockerfile").exists() else None
RESULTS = (ROOT / "data" / "eval" / "RESULTS.md").read_text(encoding="utf-8")

EXPECTED_VARIABLES = {
    "SARVAM_API_KEY",
    "APP_PORT",
    "APP_BIND",
    "NADI_ENABLE_PROBE",
    "NADI_DEBUG_VOICE",
    "NADI_DEBUG_TRACE",
    "ALLOWED_HOSTS",
    "LOG_LEVEL",
    "WEB_CONCURRENCY",
    "NADI_DATA_DIR",
    "NADI_RUNTIME_DIR",
    "NADI_SCHEDULER_ENABLED",
    "NADI_SEED_DEMO",
    "NADI_OCR_ENGINE",
}

PINNED_LIMITS = [
    "Stop is cleared only by demo reset. There is no in-product resume.",
    'A setup call answered "No", or a stop phrase on the setup call, is "Not now" per D-P6: nothing saved, '
    '"Call again" offered, no stop flag, no refusal alert.',
    'Uncalled doses read "Not called" and do not escalate.',
    "Hindi is not native-reviewed.",
    "Real-mic voice is untested",
    "The phone is simulated in the browser. No claim of real phone calls.",
    'The greeting "Namaste {name}." is browser-voiced or caption-only, not Bulbul.',
    "Questions on the patient screen are answered from the saved plan only: without a key by four fixed intents, "
    "with a key by sarvam-105b behind the PII scrubber with a plan-only prompt, reasoning off, 160 tokens, "
    "an 8 second timeout and a strict output check, otherwise the fixed line.",
    'This is the one deliberate exception to "no free-form LLM text to patients" (D-07 over CLAUDE.md). '
    "The output check is heuristic, not a proof; Hindi model answers are checked for digits, times, advice words, "
    "drugs.csv names and Latin-script words only (Devanagari words are not vocabulary-checked), and the Hindi "
    "wording is Claude-authored, not native-reviewed.",
    "Nothing a patient asks or hears is stored or logged, and the answer bubbles vanish on reload; "
    "the only write is the fixed warning alert.",
    "The live model path was tested with fakes only and needs a developer check with a real key.",
    '"Stop calling me" typed or spoken into the question box is not a call stop (CALL-11 is on calls); '
    "it gets the fixed line.",
    "The mic appears on the patient screen only after a plan is saved.",
    "answers themselves are browser voice only",
    "an identifier spoken as number words is not detected",
    "The setup call's Yes saves the schedule and the meal times in two transactions",
    "The Hindi phrase and warning-word lists are not native-reviewed.",
    "so their scores are regression guards",
]

REVIEW_WARNING_TITLES = [
    "Phase 2 mutation routes can change a chat prescription mid-call, causing a 500 or a saved plan different from the one told",
    '"I am having dinner at 8" is not read, because the word "am" is taken as an a.m. marker',
    'Boundary words are accepted as exact meal times ("before 8", "8 baje ke baad", "8 baje tak")',
    "Bedtime windows after midnight parse but can never be accepted, and the answer is a misleading message",
]
REVIEW_INFO_TITLES = [
    "Phone-number masking on the dashboard is cosmetic; the API returns full numbers unauthenticated",
    "Hand-written fixtures carry invented per-field confidences that the cards render like model output",
    "TTS cache keeps audio of any OCR text that is spoken",
]

STATUSES = {"Built and tested", "Built, not verified live", "Demo only", "Measured live"}
ALLOWED_TOP = {"app", "tests", "data", "scripts", "README.md", "CLAIMS.md", "Dockerfile", "docker-compose.yml"}

NOT_CLAIMED_TOPICS = [
    "Real phone or WhatsApp calls",
    "Tamil and Kannada",
    "Hands-free or auto-listen voice",
    "Ask Nadi as an any-time voice assistant",
    "Medical advice of any kind",
    'The word "verified" for adherence',
    "The accuracy of Sarvam Vision on real handwriting",
    "Do not claim Hindi dose-call quality.",
    "Free-form model text never reaching patients",
    "Real-microphone voice on real devices",
    "Resuming calls after a stop",
]


def _compose_variables() -> set[str]:
    names = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", COMPOSE))
    in_env = False
    for line in COMPOSE.splitlines():
        if re.match(r"^\s{4}environment:\s*$", line):
            in_env = True
            continue
        if in_env:
            match = re.match(r"^\s{6}([A-Z][A-Z0-9_]*):", line)
            if match:
                names.add(match.group(1))
            elif line.strip() and not line.startswith(" " * 6):
                in_env = False
    return names


def _section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\s*$(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match, f"no '## {heading}' section"
    return match.group(1)


def _claim_rows() -> list[list[str]]:
    rows = []
    for line in CLAIMS.splitlines():
        if line.startswith("| C-"):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    return rows


# -- variables ---------------------------------------------------------------------------------------------


def test_the_variable_set_is_exactly_the_fourteen_the_app_and_compose_read():
    found = {name.upper() for name in Settings.model_fields} | _compose_variables()
    assert found == EXPECTED_VARIABLES, found ^ EXPECTED_VARIABLES


@pytest.mark.parametrize("name", sorted(EXPECTED_VARIABLES))
def test_every_variable_is_in_the_readme_and_in_env_example(name):
    assert name in README, f"{name} missing from README.md"
    assert name in ENV_EXAMPLE, f"{name} missing from .env.example"


def test_the_sarvam_key_line_of_env_example_is_empty():
    lines = [line for line in ENV_EXAMPLE.splitlines() if line.startswith("SARVAM_API_KEY")]
    assert lines == ["SARVAM_API_KEY="], lines


# -- Dockerfile --------------------------------------------------------------------------------------------


@pytest.mark.skipif(DOCKERFILE is None, reason="the Dockerfile is not copied into the image")
def test_the_dockerfile_copies_the_four_root_files_by_name_and_never_the_context():
    copies = [line for line in DOCKERFILE.splitlines() if line.startswith("COPY ")]
    root = [line for line in copies if "README.md" in line]
    assert root == ["COPY README.md CLAIMS.md .env.example docker-compose.yml ./"], root
    for line in copies:
        parts = line.split()[1:-1]
        assert "." not in parts and "./" not in parts, line
        assert not any(part in (".env", ".env.*") or (part.startswith(".env") and part != ".env.example") for part in parts), line


# -- README ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sentence", PINNED_LIMITS + REVIEW_WARNING_TITLES + REVIEW_INFO_TITLES)
def test_every_pinned_sentence_is_in_the_readme(sentence):
    assert sentence in README


def test_the_readme_links_the_results_and_the_claims():
    assert "data/eval/RESULTS.md" in README and "CLAIMS.md" in README


def test_the_readme_has_the_judge_sections_in_order():
    headings = re.findall(r"^## (.+)$", README, re.M)
    expected = [
        "What is real and what is simulated",
        "Run it",
        "Try the demo",
        "Demo versus live",
        "Environment variables",
        "Measure it",
        "Known limits",
        "Security and privacy",
        "Repository map",
    ]
    positions = [headings.index(h) for h in expected]
    assert positions == sorted(positions)


def test_the_readme_and_claims_hold_no_filler_and_no_key_value():
    for text in (README, CLAIMS):
        low = text.lower()
        for word in ("placeholder", "for now", "will be wired", "written by voice"):
            assert word not in low, word
        assert not re.search(r"SARVAM_API_KEY=[A-Za-z0-9]", text)


# -- CLAIMS ------------------------------------------------------------------------------------------------


def test_the_claims_table_has_enough_rows_with_a_valid_status():
    rows = _claim_rows()
    assert len(rows) >= 15, len(rows)
    ids = [row[0] for row in rows]
    assert len(set(ids)) == len(ids)
    for row in rows:
        assert len(row) == 5, row
        assert row[3] in STATUSES, row


def test_every_evidence_token_resolves():
    checked = 0
    for row in _claim_rows():
        tokens = re.findall(r"`([^`]+)`", row[2])
        assert tokens, f"{row[0]} has no evidence"
        for token in tokens:
            path_text, _, test_name = token.partition("::")
            assert path_text.split("/")[0] in ALLOWED_TOP, f"{row[0]}: {token} is outside the image"
            assert ".planning" not in token
            path = ROOT / path_text
            if path_text == "Dockerfile" and not path.exists():
                continue
            assert path.exists(), f"{row[0]}: {path_text} does not exist"
            if test_name:
                source = path.read_text(encoding="utf-8")
                assert re.search(rf"^(async )?def {re.escape(test_name)}\(", source, re.M), f"{row[0]}: {token}"
            checked += 1
    assert checked > 30


def test_the_hindi_sentence_is_in_claims_and_the_not_claimed_topics_are_listed():
    assert "Do not claim Hindi dose-call quality." in CLAIMS
    section = _section(CLAIMS, "Not claimed")
    for topic in NOT_CLAIMED_TOPICS:
        assert topic in section, topic


def _results_are_live() -> bool:
    return any(line.strip().startswith("mode: live") for line in RESULTS.splitlines()[:5])


def test_latency_is_not_claimed_until_a_live_run_exists():
    rows = _claim_rows()
    latency_rows = [row for row in rows if "latency" in row[1].lower()]
    section = _section(CLAIMS, "Not claimed")
    if _results_are_live():
        assert all(row[3] == "Measured live" for row in latency_rows), latency_rows
        assert latency_rows or "latency" in section.lower()
    else:
        assert not latency_rows, latency_rows
        assert "Latency numbers" in section


def test_no_claim_is_marked_measured_live_without_a_live_results_file():
    measured = [row for row in _claim_rows() if row[3] == "Measured live"]
    assert not measured or _results_are_live()


# -- results -----------------------------------------------------------------------------------------------


def test_the_results_file_has_its_title_and_a_mode_line():
    assert RESULTS.startswith("# Nadi eval results")
    assert any(line.startswith("mode: ") for line in RESULTS.splitlines()[:5])
