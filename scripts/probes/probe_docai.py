"""Day-1 probe: what does Sarvam Document AI make of the three sample prescriptions?

Run it with:  bash scripts/probes/run.sh scripts/probes/probe_docai.py

It reads SARVAM_API_KEY from the environment (Compose interpolates the local
.env), records one fixture per sample (errors included, decision D-14) and
rewrites the `probe:docai` block of 01-PROBES.md with a GO or FALLBACK decision.

The key is never printed: only "Sarvam key present: yes|no".
"""

import argparse
import asyncio
import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.clock import Clock
from app.config import Settings, has_sarvam_key
from app.providers.sarvam.client import SarvamClient, quiet_http_logs
from app.providers.sarvam.docai import (
    DOCAI_EXTRACT_PATH,
    MEDICINE_FIELDS,
    SUCCESS_STATUSES,
    ExtractOutcome,
    run_extract,
)

DEFAULT_PROBES_FILE = ".planning/phases/01-skeleton-demo-mode/01-PROBES.md"
PROBES_HEADING = "# Phase 1 — Day-1 live probe results"
NO_KEY_MESSAGE = (
    "SARVAM_API_KEY is not set — put it in .env and run: "
    "bash scripts/probes/run.sh scripts/probes/probe_docai.py"
)
NEXT_STEP = (
    "rerun with --upload zip or --schema flat; if Document AI still fails, record it "
    "and pick a fallback vision provider per D-14"
)
FIXTURE_VERSION = 1


@dataclass
class SampleResult:
    sample_id: str
    outcome: ExtractOutcome
    medicines: list[dict[str, Any]] = field(default_factory=list)
    confidences: list[float] = field(default_factory=list)

    @property
    def reached_success(self) -> bool:
        return self.outcome.status in SUCCESS_STATUSES

    @property
    def fields_total(self) -> int:
        return len(self.medicines) * len(MEDICINE_FIELDS)

    @property
    def fields_non_null(self) -> int:
        return sum(
            1
            for medicine in self.medicines
            for name in MEDICINE_FIELDS
            if medicine.get(name) is not None
        )

    @property
    def brands_found(self) -> int:
        return sum(1 for m in self.medicines if m.get("brand") not in (None, ""))


def _result_body(response: Any) -> Any:
    """The extracted fields live under `result`; be tolerant of other nestings."""
    if not isinstance(response, dict):
        return None
    for key in ("result", "results", "output", "data"):
        if isinstance(response.get(key), dict):
            return response[key]
    return response


def extract_medicines(response: Any) -> list[dict[str, Any]]:
    """Pull medicine dicts out of an array-schema or flat-schema result."""
    body = _result_body(response)
    if not isinstance(body, dict):
        return []
    items = body.get("medicines")
    if isinstance(items, list):
        return [item for item in items if isinstance(item, dict)]
    medicines: list[dict[str, Any]] = []
    for slot in range(1, 50):
        probe_keys = [f"m{slot}_{name}" for name in MEDICINE_FIELDS]
        if not any(key in body for key in probe_keys):
            break
        medicine = {name: body.get(f"m{slot}_{name}") for name in MEDICINE_FIELDS}
        if any(value is not None for value in medicine.values()):
            medicines.append(medicine)
    return medicines


def collect_confidences(node: Any) -> list[float]:
    """Every numeric `confidence` anywhere in the response (shape is unverified)."""
    found: list[float] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "confidence" and isinstance(value, (int, float)) and not isinstance(value, bool):
                found.append(float(value))
            else:
                found.extend(collect_confidences(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(collect_confidences(item))
    return found


def decide(results: list[SampleResult]) -> tuple[str, str]:
    """GO when every probed sample completed and the printed one has a medicine brand."""
    if not results:
        return "FALLBACK", f"no sample images were probed. Next: {NEXT_STEP}"
    failed = [r.sample_id for r in results if not r.reached_success]
    if failed:
        return (
            "FALLBACK",
            f"sample(s) {', '.join(failed)} did not reach completed or partially_completed. "
            f"Next: {NEXT_STEP}",
        )
    printed = next((r for r in results if r.sample_id == "printed"), results[0])
    if printed.brands_found < 1:
        return (
            "FALLBACK",
            f"the {printed.sample_id} sample completed but no medicine with a non-null brand was read. "
            f"Next: {NEXT_STEP}",
        )
    return "GO", f"every probed sample completed and {printed.sample_id} has {printed.brands_found} medicine(s) with a brand"


def write_probe_block(path: Path, name: str, markdown: str) -> None:
    """Replace (or append) the block between the probe:{name} markers."""
    start = f"<!-- probe:{name}:start -->"
    end = f"<!-- probe:{name}:end -->"
    block = f"{start}\n{markdown.rstrip()}\n{end}"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text(encoding="utf-8") if path.exists() else f"{PROBES_HEADING}\n"
    s, e = text.find(start), text.find(end)
    if s != -1 and e != -1 and e > s:
        text = text[:s] + block + text[e + len(end):]
    else:
        text = text.rstrip("\n") + f"\n\n{block}\n"
    path.write_text(text, encoding="utf-8")


def render_block(results: list[SampleResult], decision: str, reason: str, run_at: str, language: str, mode: str) -> str:
    lines = [
        "## Document AI (Sarvam Vision) on the 3 sample prescriptions",
        "",
        "| Sample | Status | Latency ms | Medicines found | Non-null fields / total | Per-field confidence | Upload | Schema |",
        "|--------|--------|-----------|-----------------|--------------------------|----------------------|--------|--------|",
    ]
    for r in results:
        if r.confidences:
            conf = f"yes ({min(r.confidences):.2f}-{max(r.confidences):.2f})"
        else:
            conf = "no"
        lines.append(
            f"| {r.sample_id} | {r.outcome.status} | {r.outcome.latency_ms} | {len(r.medicines)} "
            f"| {r.fields_non_null} / {r.fields_total} | {conf} | {r.outcome.upload} | {r.outcome.schema_variant} |"
        )
    errors = [r for r in results if r.outcome.error]
    if errors:
        lines += ["", "Errors (recorded as returned):"]
        for r in errors:
            err = r.outcome.error or {}
            lines.append(f"- {r.sample_id}: status {err.get('status')}, {err.get('message')}")
    lines += [
        "",
        f"**Decision: {decision}** — {reason}",
        "",
        f"Run at {run_at} (language {language}, mode {mode}). Fixtures are in data/samples/fixtures/.",
    ]
    return "\n".join(lines)


def build_fixture(sample_id: str, image_bytes: bytes, outcome: ExtractOutcome, recorded_at: str) -> dict[str, Any]:
    # Only this function makes a "recorded" fixture, and only after a live call
    # in this run: hand-made or edited fixtures must say "hand_written".
    return {
        "fixture_version": FIXTURE_VERSION,
        "sample_id": sample_id,
        "provenance": {
            "kind": "recorded",
            "provider": "sarvam-docai",
            "endpoint": DOCAI_EXTRACT_PATH,
            "recorded_at": recorded_at,
            "latency_ms": outcome.latency_ms,
            "job_status": outcome.status,
            "job_id": outcome.job_id,
            "upload": outcome.upload,
            "schema_variant": outcome.schema_variant,
            "image_sha256": hashlib.sha256(image_bytes).hexdigest(),
        },
        "request_schema": outcome.request_schema,
        "response": outcome.response,
        "error": outcome.error,
    }


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Probe Sarvam Document AI on the sample prescriptions.")
    p.add_argument("--samples", default="printed,neat,messy")
    p.add_argument("--samples-dir", default="data/samples")
    p.add_argument("--fixtures-dir", default="data/samples/fixtures")
    p.add_argument("--probes-file", default=DEFAULT_PROBES_FILE)
    p.add_argument("--upload", choices=("image", "zip"), default="image")
    p.add_argument("--schema", choices=("array", "flat"), default="array")
    p.add_argument("--language", default="en-IN")
    p.add_argument("--mode", choices=("basic", "advanced"), default="basic")
    p.add_argument("--no-auto-fallback", action="store_true")
    return p.parse_args(argv)


async def _probe(args: argparse.Namespace, key: str, transport: Any, sleep: Any) -> int:
    clock = Clock()
    samples_dir, fixtures_dir = Path(args.samples_dir), Path(args.fixtures_dir)
    results: list[SampleResult] = []
    extra: dict[str, Any] = {"sleep": sleep} if sleep is not None else {}
    client_kwargs: dict[str, Any] = {"transport": transport}
    if sleep is not None:
        client_kwargs["sleep"] = sleep

    async with SarvamClient(key, **client_kwargs) as client:
        for sample_id in [s.strip() for s in args.samples.split(",") if s.strip()]:
            image_path = samples_dir / f"{sample_id}.jpg"
            if not image_path.exists():
                print(f"{sample_id}: not found at {image_path}, skipped (run scripts/prepare_samples.py first)")
                continue
            image_bytes = image_path.read_bytes()
            outcome = await run_extract(
                client,
                image_bytes=image_bytes,
                file_name=image_path.name,
                upload=args.upload,
                schema_variant=args.schema,
                auto_fallback=not args.no_auto_fallback,
                language=args.language,
                mode=args.mode,
                **extra,
            )
            fixtures_dir.mkdir(parents=True, exist_ok=True)
            fixture = build_fixture(sample_id, image_bytes, outcome, clock.now_iso())
            (fixtures_dir / f"{sample_id}.json").write_text(
                json.dumps(fixture, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            result = SampleResult(
                sample_id,
                outcome,
                extract_medicines(outcome.response),
                collect_confidences(outcome.response),
            )
            results.append(result)
            print(
                f"{sample_id}: {outcome.status} in {outcome.latency_ms} ms, "
                f"{len(result.medicines)} medicine(s), upload={outcome.upload}, schema={outcome.schema_variant}"
            )

    decision, reason = decide(results)
    write_probe_block(
        Path(args.probes_file),
        "docai",
        render_block(results, decision, reason, clock.now_iso(), args.language, args.mode),
    )
    print(f"Decision: {decision} — {reason}")
    print(f"Wrote {args.probes_file}")
    return 0


def main(argv: list[str] | None = None, *, transport: Any = None, sleep: Any = None) -> int:
    quiet_http_logs()
    args = _parse_args(argv)
    settings = Settings()
    present = has_sarvam_key(settings)
    print(f"Sarvam key present: {'yes' if present else 'no'}")
    if not present:
        print(NO_KEY_MESSAGE, file=sys.stderr)
        return 2
    return asyncio.run(_probe(args, settings.sarvam_api_key.strip(), transport, sleep))


if __name__ == "__main__":
    sys.exit(main())
