"""Day-1 probe: audition Bulbul speakers in English and Hindi.

Run it with:  bash scripts/probes/run.sh scripts/probes/probe_tts.py

For each candidate speaker it speaks the test-call line and a brand sentence
("Dolo 650 ... 5 days") so you can hear brand and number pronunciation
(pitfall P10), saves the mp3s under scripts/probes/out/tts/ (gitignored) and
rewrites the `probe:tts` block of 01-PROBES.md. A rejected speaker is recorded
with Bulbul's own message (it lists the valid speakers) and the run continues.

The key is never printed: only "Sarvam key present: yes|no".
"""

import argparse
import asyncio
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.clock import Clock
from app.config import Settings, has_sarvam_key
from app.providers.sarvam.client import SarvamClient, SarvamError, quiet_http_logs
from app.providers.sarvam.tts import SarvamTTS
from app.refdata.loader import load_reference_data
from app.voice import LANG_CODES, load_voice_config
from scripts.probes.probe_docai import DEFAULT_PROBES_FILE, write_probe_block

NO_KEY_MESSAGE = (
    "SARVAM_API_KEY is not set — put it in .env and run via scripts/probes/run.sh"
)
BRAND_SENTENCES = {
    "en": "Dolo 650: one tablet after breakfast and one after dinner, for 5 days.",
    "hi": "Dolo 650: नाश्ते के बाद एक गोली और रात के खाने के बाद एक गोली, 5 दिन तक।",
}
TEXT_LABELS = ("test call", "brand sentence")
NEXT_STEP = (
    "Next: listen to the files in scripts/probes/out/tts/, then run "
    "bash scripts/probes/run.sh scripts/pregen_audio.py --speaker-en NAME --speaker-hi NAME"
)


@dataclass
class Row:
    lang: str
    speaker: str
    n: int
    status: str
    latency_ms: int
    size: int
    file: str | None
    error: str | None = None


def _cell(text: str) -> str:
    return text.replace("|", "/").replace("\n", " ")


def render_block(rows: list[Row], model: str, pace: float, run_at: str) -> str:
    lines = [
        "## Bulbul speaker audition (en-IN and hi-IN)",
        "",
        f"Model {model}, pace {pace:g}. Text 1 is the test-call line, text 2 the brand sentence.",
        "",
        "| Language | Speaker | Text | Status | Latency ms | Bytes | File |",
        "|----------|---------|------|--------|-----------|-------|------|",
    ]
    for r in rows:
        lines.append(
            f"| {LANG_CODES[r.lang]} | {r.speaker} | {r.n} ({TEXT_LABELS[r.n - 1]}) | {r.status} "
            f"| {r.latency_ms} | {r.size} | {r.file or '-'} |"
        )
    errors = [r for r in rows if r.error]
    if errors:
        lines += ["", "Errors (recorded as returned):"]
        for r in errors:
            lines.append(f"- {r.lang} {r.speaker} text {r.n}: {_cell(r.error or '')}")
    lines += ["", NEXT_STEP, "", f"Run at {run_at}."]
    return "\n".join(lines)


def _csv(value: str | None) -> list[str] | None:
    if value is None:
        return None
    return [item.strip() for item in value.split(",") if item.strip()]


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Audition Bulbul speakers for en-IN and hi-IN.")
    p.add_argument("--langs", default="en,hi")
    p.add_argument("--speakers-en", default=None, help="comma-separated; default: voice.json candidates")
    p.add_argument("--speakers-hi", default=None, help="comma-separated; default: voice.json candidates")
    p.add_argument("--model", default=None, help="default: voice.json model")
    p.add_argument("--data-dir", default="data")
    p.add_argument("--out", default="scripts/probes/out/tts")
    p.add_argument("--probes-file", default=DEFAULT_PROBES_FILE)
    return p.parse_args(argv)


async def _probe(args: argparse.Namespace, key: str, transport: Any) -> int:
    clock = Clock()
    data_dir, out_dir = Path(args.data_dir), Path(args.out)
    voice = load_voice_config(data_dir)
    ref = load_reference_data(data_dir)
    model = args.model or voice.model
    langs = [lang for lang in (_csv(args.langs) or []) if lang in LANG_CODES]
    chosen = {"en": _csv(args.speakers_en), "hi": _csv(args.speakers_hi)}
    out_dir.mkdir(parents=True, exist_ok=True)

    rows: list[Row] = []
    async with SarvamClient(key, transport=transport) as client:
        tts = SarvamTTS(client)
        for lang in langs:
            texts = [ref.phrases[lang]["test_call"], BRAND_SENTENCES[lang]]
            for speaker in chosen[lang] or voice.candidates.get(lang, []):
                for n, text in enumerate(texts, start=1):
                    started = time.perf_counter()
                    try:
                        audio = await tts.synthesize(
                            text,
                            lang_code=LANG_CODES[lang],
                            speaker=speaker,
                            model=model,
                            pace=voice.pace,
                            codec=voice.codec,
                        )
                    except (SarvamError, httpx.HTTPError, ValueError) as exc:
                        latency = round((time.perf_counter() - started) * 1000)
                        status = f"error {exc.status}" if isinstance(exc, SarvamError) else "error"
                        message = exc.message if isinstance(exc, SarvamError) else str(exc)
                        rows.append(Row(lang, speaker, n, status, latency, 0, None, message))
                        print(f"{lang} {speaker} text {n}: {status} ({message})")
                        continue
                    latency = round((time.perf_counter() - started) * 1000)
                    name = f"{lang}_{speaker}_{n}.mp3"
                    (out_dir / name).write_bytes(audio)
                    rows.append(Row(lang, speaker, n, "ok", latency, len(audio), name))
                    print(f"{lang} {speaker} text {n}: ok in {latency} ms, {len(audio)} bytes -> {name}")

    write_probe_block(Path(args.probes_file), "tts", render_block(rows, model, voice.pace, clock.now_iso()))
    print(NEXT_STEP)
    print(f"Wrote {args.probes_file}")
    return 0


def main(argv: list[str] | None = None, *, transport: Any = None) -> int:
    quiet_http_logs()
    args = _parse_args(argv)
    settings = Settings()
    present = has_sarvam_key(settings)
    print(f"Sarvam key present: {'yes' if present else 'no'}")
    if not present:
        print(NO_KEY_MESSAGE, file=sys.stderr)
        return 2
    return asyncio.run(_probe(args, settings.sarvam_api_key.strip(), transport))


if __name__ == "__main__":
    sys.exit(main())
