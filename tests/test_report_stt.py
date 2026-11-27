"""report_stt.py writes the probe:stt block and handles a missing log (the session not run yet)."""

import json

from scripts.probes.report_stt import NOT_RUN, main, render_block


def test_a_missing_log_lists_every_browser_as_not_run(tmp_path):
    probes = tmp_path / "PROBES.md"
    assert main(["--log-file", str(tmp_path / "none.jsonl"), "--probes-file", str(probes)]) == 0
    text = probes.read_text(encoding="utf-8")
    assert text.count("<!-- probe:stt:start -->") == 1
    for browser in ("Chrome desktop", "Android Chrome", "iPhone Safari"):
        assert f"- {browser}: {NOT_RUN}" in text
    assert "GO" not in text.replace("no GO or FALLBACK", "")


def test_logged_tries_are_reported_and_unrun_browsers_stay_not_run(tmp_path):
    log = tmp_path / "stt.jsonl"
    log.write_text(
        json.dumps(
            {"browser": "Chrome desktop", "mime": "audio/webm", "bytes": 10, "duration_ms": 900,
             "status": "ok", "transcript": "Dolo 650", "latency_ms": 700}
        )
        + "\n",
        encoding="utf-8",
    )
    probes = tmp_path / "PROBES.md"
    main(["--log-file", str(log), "--probes-file", str(probes)])
    text = probes.read_text(encoding="utf-8")
    assert "- Chrome desktop: GO" in text
    assert f"- iPhone Safari: {NOT_RUN}" in text and f"- Android Chrome: {NOT_RUN}" in text


def test_rerunning_replaces_the_block(tmp_path):
    probes = tmp_path / "PROBES.md"
    main(["--log-file", str(tmp_path / "none.jsonl"), "--probes-file", str(probes)])
    main(["--log-file", str(tmp_path / "none.jsonl"), "--probes-file", str(probes)])
    assert probes.read_text(encoding="utf-8").count("probe:stt:start") == 1


def test_render_block_never_claims_a_decision_without_rows():
    assert "GO" not in render_block([], "now").replace("no GO or FALLBACK", "")
