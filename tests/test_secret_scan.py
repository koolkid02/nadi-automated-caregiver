"""The secret scanner's pure functions. Sample strings are built at run time so this file carries no key-shaped text."""

import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location("secret_scan", Path(__file__).resolve().parent.parent / "scripts" / "secret_scan.py")
scan = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(scan)

LONG = "".join(["a1b2", "c3d4", "e5f6", "g7h8", "i9j0", "k1l2"])  # 24 characters, letters and digits
KEYWORD = "api" + "_key"


@pytest.mark.parametrize(
    "line,kind",
    [
        (f'{KEYWORD} = "{LONG}"', "assigned-secret"),
        (f"password: {LONG}", "assigned-secret"),
        (f"X-Subscription: {LONG}", "assigned-secret"),
        ("Authorization: " + "Bear" + "er " + LONG, "bearer-token"),
        ("token is " + "sk" + "_" + LONG, "sk-token"),
        ("SARVAM" + "_API_" + "KEY" + "=" + "abc123", "sarvam-key"),
    ],
)
def test_key_shaped_lines_are_flagged(line, kind):
    assert kind in scan.scan_line(line)


@pytest.mark.parametrize(
    "line",
    [
        "SARVAM" + "_API_" + "KEY" + "=",
        "SARVAM" + "_API_" + "KEY" + ": ${SARVAM" + "_API_" + "KEY:-}",
        f"{KEYWORD} = <your key here>",
        f"{KEYWORD} = ${{{LONG}}}",
        f"{KEYWORD} = abc123",
        f"{KEYWORD} = some_long_identifier_without_digits",
        "Bear" + "er {key}",
        "an ordinary sentence about keys and tokens",
    ],
)
def test_empty_interpolated_template_and_short_values_are_ignored(line):
    assert scan.scan_line(line) == []


def test_a_finding_shows_three_characters_and_never_the_value():
    text = scan.format_finding("assigned-secret", "0123456789abcdef", "app/x.py", LONG)
    assert "assigned-secret" in text and "0123456789" in text and "app/x.py" in text
    assert LONG[:3] + "(redacted)" in text
    assert LONG not in text and LONG[:4] not in text


@pytest.mark.parametrize(
    "path,flagged",
    [
        (".env", True),
        (".env.local", True),
        ("deploy/.env.production", True),
        (".env.example", False),
        ("deploy/.env.example", False),
        ("README.md", False),
        ("app/environment.py", False),
    ],
)
def test_environment_file_names(path, flagged):
    assert scan.is_env_file(path) is flagged


def test_main_returns_one_on_a_finding_and_zero_with_the_ok_line(monkeypatch, capsys):
    monkeypatch.setattr(scan, "scan_history", lambda: (["x commit=1 path=p value=abc(redacted)"], 3))
    monkeypatch.setattr(scan, "scan_tree", lambda: ([], 5))
    monkeypatch.setattr(scan, "scan_env_files", lambda: [])
    assert scan.main() == 1
    assert "abc(redacted)" in capsys.readouterr().out

    monkeypatch.setattr(scan, "scan_history", lambda: ([], 3))
    assert scan.main() == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out[-1].startswith("SECRET SCAN OK") and "3 commits" in out[-1] and "5 files" in out[-1]
