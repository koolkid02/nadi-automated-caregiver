#!/usr/bin/env python3
"""Scan every commit on every ref, and the tracked files, for anything shaped like a key. Standard library only.

Run it on the host (the image has no git):  python3 scripts/secret_scan.py

It checks added lines only in history, flags a committed environment file other than .env.example, and never prints a
value: a finding shows the kind, the commit, the path and at most the first three characters followed by "(redacted)".
Exit 0 and a last line starting "SECRET SCAN OK" when nothing is found, 1 otherwise.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (path prefix, reason). A false positive is added here with a one-line reason. 
ALLOWLIST: list[tuple[str, str]] = [
    ("tests/test_eval.py", "DUMMY_KEY is a made-up fixture string for the fake live providers, not a credential"),
]

_NAME = r"[A-Za-z0-9_.\-]*(?:key|secret|token|password|passwd|subscription)[A-Za-z0-9_.\-]*"
_ASSIGNED = re.compile(rf"(?i)\b{_NAME}\s*[:=]\s*[\"']?([A-Za-z0-9_\-./+=]{{20,}})")
_BEARER = re.compile(r"Bearer\s+([A-Za-z0-9._\-]{20,})")
_SK = re.compile(r"\b(sk_[A-Za-z0-9]{16,})")
_SARVAM = re.compile(r"SARVAM_API_KEY[:=][\"']?([A-Za-z0-9][A-Za-z0-9_\-]*)")


def _looks_like_a_secret(value: str) -> bool:
    """A long value that mixes letters and digits; plain identifiers and paths without digits are not keys."""
    return any(c.isdigit() for c in value) and any(c.isalpha() for c in value)


def scan_values(text: str) -> list[tuple[str, str]]:
    """(kind, value) for every key-shaped thing on one line. The value is for redaction only, never for printing."""
    found: list[tuple[str, str]] = []
    for match in _ASSIGNED.finditer(text):
        value = match.group(1)
        if value.startswith(("${", "<")) or not _looks_like_a_secret(value):
            continue
        found.append(("assigned-secret", value))
    for match in _BEARER.finditer(text):
        found.append(("bearer-token", match.group(1)))
    for match in _SK.finditer(text):
        found.append(("sk-token", match.group(1)))
    for match in _SARVAM.finditer(text):
        found.append(("sarvam-key", match.group(1)))
    return found


def scan_line(text: str) -> list[str]:
    """The kinds of finding on one line (empty when the line is clean)."""
    return [kind for kind, _ in scan_values(text)]


def redact(value: str) -> str:
    return value[:3] + "(redacted)"


def format_finding(kind: str, commit: str, path: str, value: str) -> str:
    return f"{kind} commit={commit[:10] or '-'} path={path} value={redact(value)}"


def is_env_file(path: str) -> bool:
    """A file whose name starts with a dot-env prefix, except .env.example."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    return name.startswith(".env") and name != ".env.example"


def _allowed(path: str) -> bool:
    return any(path.startswith(prefix) for prefix, _reason in ALLOWLIST)


def _git(*args: str) -> subprocess.Popen:
    return subprocess.Popen(["git", "-C", str(ROOT), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _git_text(*args: str) -> str:
    done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True)
    return done.stdout.decode("utf-8", errors="replace")


def scan_history() -> tuple[list[str], int]:
    """Added lines of every commit on every ref. Returns (findings, commits scanned)."""
    findings: list[str] = []
    commits = 0
    commit = ""
    path = ""
    proc = _git("log", "--all", "-p", "--no-color", "--no-ext-diff", "--unified=0", "--format=@@commit %H")
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.decode("utf-8", errors="replace").rstrip("\n")
        if line.startswith("@@commit "):
            commit = line[len("@@commit "):]
            commits += 1
        elif line.startswith("+++ "):
            target = line[4:]
            path = target[2:] if target.startswith("b/") else target
        elif line.startswith("+") and not _allowed(path):
            for kind, value in scan_values(line[1:]):
                findings.append(format_finding(kind, commit, path, value))
    if proc.wait() != 0:
        raise RuntimeError("git log failed: " + (proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""))
    return findings, commits


def scan_tree() -> tuple[list[str], int]:
    """Text files in the index. Returns (findings, files scanned)."""
    findings: list[str] = []
    scanned = 0
    for path in _git_text("ls-files").splitlines():
        if _allowed(path):
            continue
        try:
            data = (ROOT / path).read_bytes()
        except OSError:
            continue
        if b"\0" in data[:8000]:
            continue
        scanned += 1
        for line in data.decode("utf-8", errors="replace").splitlines():
            for kind, value in scan_values(line):
                findings.append(format_finding(kind, "tree", path, value))
    return findings, scanned


def scan_env_files() -> list[str]:
    """Every path ever committed on any ref, or in the index, that is an environment file other than .env.example."""
    names = set(_git_text("log", "--all", "--name-only", "--pretty=format:").splitlines())
    names |= set(_git_text("ls-files").splitlines())
    return [f"env-file commit=- path={name} value=-" for name in sorted(names) if name and is_env_file(name)]


def main() -> int:
    history, commits = scan_history()
    tree, files = scan_tree()
    env = scan_env_files()
    findings = history + tree + env
    if findings:
        for finding in sorted(set(findings)):
            print("FINDING " + finding)
        print(f"SECRET SCAN FOUND {len(set(findings))} finding(s) in {commits} commits and {files} files")
        return 1
    print(f"SECRET SCAN OK: {commits} commits and {files} files scanned, no key and no environment file committed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
