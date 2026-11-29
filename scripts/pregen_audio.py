"""Pre-generate the committed demo audio (decision D-06) and pin the chosen voices (D-16).

Run it with:
  bash scripts/probes/run.sh scripts/pregen_audio.py --speaker-en priya --speaker-hi ritu
  bash scripts/probes/run.sh scripts/pregen_audio.py --dry-run     (no key needed)

For every fixed phrase (no "{slot}" in it, and not a chat_ phrase: chat lines are text only) in English and Hindi, and every line spoken
on the scripted path through the three samples (app/rx/demo_walk.py demo_lines), on the scripted
setup call over them (setup_call_lines) and on the dose calls and their conversation (dose_call_lines, plan 03-08:
built with the functions the app speaks), it writes
data/audio/{key}.mp3, where the key is app.voice.speech_key, exactly what the app
looks up. data/audio/manifest.json is rebuilt from the current phrase set, and any
mp3 the manifest no longer references is reported as stale. Commit data/audio/ so
judges without a key still hear the real Sarvam voice. The name-bearing greeting ("Namaste {name}.") and the chat
lines are never voiced.

voice.json is pinned (pinned true, pinned_at) only after every phrase was
generated, so a mistyped speaker name is never pinned. The key is never printed.
"""

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.clock import Clock
from app.config import Settings, has_sarvam_key
from app.providers.sarvam.client import SarvamClient, SarvamError, quiet_http_logs
from app.providers.sarvam.tts import SarvamTTS
from app.refdata.loader import load_reference_data
from app.rx.demo_walk import demo_lines, dose_call_lines, setup_call_lines
from app.speech import KEY_RE, committed_audio_path, write_audio_atomic
from app.voice import LANG_CODES, VoiceConfig, load_voice_config, save_voice_config, speech_key
from scripts.probes.probe_docai import DEFAULT_PROBES_FILE, write_probe_block

NO_KEY_MESSAGE = (
    "SARVAM_API_KEY is not set — put it in .env and run via scripts/probes/run.sh"
)
MANIFEST_NAME = "manifest.json"
DEMO_PHRASE_ID = "demo_line"
CHAT_PREFIX = "chat_"  # chat lines are text only and never spoken (D-02): no mp3 is made for them


def fixed_phrases(data_dir: Path) -> list[tuple[str, str, str]]:
    """(lang, phrase_id, text) for every phrase that can be spoken without filling a slot (never a chat_ line, D-02)."""
    ref = load_reference_data(data_dir)
    return [
        (lang, phrase_id, text)
        for lang in LANG_CODES
        for phrase_id, text in ref.phrases[lang].items()
        if "{" not in text and not phrase_id.startswith(CHAT_PREFIX)
    ]


def demo_phrases(data_dir: Path, fixed: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """(lang, "demo_line", text) for every line on the scripted sample path, the scripted setup call (plan 02.1-07) and
    the scripted dose calls with their conversation (plan 03-08) that is not already a fixed phrase, each text once."""
    seen = {(lang, text) for lang, _, text in fixed}
    phrases: list[tuple[str, str, str]] = []
    for lang in LANG_CODES:
        for text in [*demo_lines(data_dir, lang), *setup_call_lines(data_dir, lang), *dose_call_lines(data_dir, lang)]:
            if (lang, text) not in seen:
                seen.add((lang, text))
                phrases.append((lang, DEMO_PHRASE_ID, text))
    return phrases


def generation_set(data_dir: Path) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    """(fixed phrases, demo and setup-call lines): together, everything a no-key judge can hear in Bulbul."""
    fixed = fixed_phrases(data_dir)
    return fixed, demo_phrases(data_dir, fixed)


def _load_manifest(audio_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads((audio_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _file_time(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()


def render_block(voice: VoiceConfig, generated: int, skipped: int, failed: int, run_at: str, pinned_now: bool) -> str:
    lines = [
        "## Pinned voice and committed demo audio",
        "",
        f"- Model: {voice.model}",
        f"- Pace: {voice.pace:g}",
        f"- Speakers: en {voice.speakers['en']}, hi {voice.speakers['hi']}",
        f"- Pinned: {'yes' if voice.pinned else 'no'}" + (f" (at {voice.pinned_at})" if voice.pinned_at else ""),
        f"- Files generated: {generated}, already present (skipped): {skipped}, failed: {failed}",
    ]
    if failed:
        lines.append("- voice.json was NOT pinned because a phrase failed; fix the speaker name and rerun.")
    elif not pinned_now and not voice.pinned:
        lines.append("- Speakers are still the defaults: rerun with --speaker-en and --speaker-hi to pin your choice.")
    lines += ["", f"Run at {run_at}. Commit data/audio/ so no-key judges hear Bulbul."]
    return "\n".join(lines)


async def _generate(
    voice: VoiceConfig, phrases: list[tuple[str, str, str]], audio_dir: Path, key: str, transport: Any, force: bool
) -> tuple[int, int, int]:
    generated = skipped = failed = 0
    data_dir = audio_dir.parent
    async with SarvamClient(key, transport=transport) as client:
        tts = SarvamTTS(client)
        for lang, phrase_id, text in phrases:
            audio_key = speech_key(voice, lang, text)
            path = committed_audio_path(data_dir, audio_key)
            if path.exists() and not force:
                skipped += 1
                print(f"{lang} {phrase_id} {audio_key}: already present, skipped")
                continue
            try:
                audio = await tts.synthesize(
                    text,
                    lang_code=LANG_CODES[lang],
                    speaker=voice.speakers[lang],
                    model=voice.model,
                    pace=voice.pace,
                    codec=voice.codec,
                )
            except (SarvamError, httpx.HTTPError, ValueError) as exc:
                failed += 1
                message = exc.message if isinstance(exc, SarvamError) else str(exc)
                print(f"{lang} {phrase_id} {audio_key}: failed ({message})")
                continue
            write_audio_atomic(path, audio)
            generated += 1
            print(f"{lang} {phrase_id} {audio_key}: generated ({len(audio)} bytes)")
    return generated, skipped, failed


def _write_manifest(voice: VoiceConfig, phrases: list[tuple[str, str, str]], data_dir: Path, now: str) -> dict[str, Any]:
    audio_dir = data_dir / "audio"
    old = _load_manifest(audio_dir)
    manifest: dict[str, Any] = {}
    for lang, phrase_id, text in phrases:
        key = speech_key(voice, lang, text)
        path = committed_audio_path(data_dir, key)
        if not path.exists():
            continue
        previous = old.get(key)
        stamp = previous.get("generated_at") if isinstance(previous, dict) else None
        manifest[key] = {
            "phrase_id": phrase_id,
            "lang": lang,
            "text": text,
            "model": voice.model,
            "speaker": voice.speakers[lang],
            "pace": voice.pace,
            "generated_at": stamp or _file_time(path),
        }
    audio_dir.mkdir(parents=True, exist_ok=True)
    (audio_dir / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def _report_stale(audio_dir: Path, manifest: dict[str, Any]) -> None:
    for path in sorted(audio_dir.glob("*.mp3")):
        if KEY_RE.fullmatch(path.stem) is None or path.stem not in manifest:
            print(f"{path.name}: stale (safe to delete)")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Pre-generate the committed Bulbul demo audio.")
    p.add_argument("--speaker-en", default=None)
    p.add_argument("--speaker-hi", default=None)
    p.add_argument("--dry-run", action="store_true", help="list keys and whether each mp3 exists; no key, no requests")
    p.add_argument("--force", action="store_true", help="regenerate files that already exist")
    p.add_argument("--data-dir", default="data")
    p.add_argument("--probes-file", default=DEFAULT_PROBES_FILE)
    return p.parse_args(argv)


def main(argv: list[str] | None = None, *, transport: Any = None) -> int:
    quiet_http_logs()
    args = _parse_args(argv)
    settings = Settings()
    present = has_sarvam_key(settings)
    print(f"Sarvam key present: {'yes' if present else 'no'}")
    if not present and not args.dry_run:
        print(NO_KEY_MESSAGE, file=sys.stderr)
        return 2

    data_dir = Path(args.data_dir)
    clock = Clock()
    voice = load_voice_config(data_dir)
    speakers = dict(voice.speakers)
    if args.speaker_en:
        speakers["en"] = args.speaker_en
    if args.speaker_hi:
        speakers["hi"] = args.speaker_hi
    # Naming a speaker is the choice, even when it matches the default.
    wants_pin = bool(args.speaker_en or args.speaker_hi)
    voice = voice.model_copy(update={"speakers": speakers})
    fixed, demo = generation_set(data_dir)
    phrases = fixed + demo
    audio_dir = data_dir / "audio"

    if args.dry_run:
        for title, group in (("Fixed phrases", fixed), ("Demo lines (scripted sample path, setup call and dose calls)", demo)):
            print(f"== {title}: {len(group)}")
            for lang, phrase_id, text in group:
                key = speech_key(voice, lang, text)
                state = "exists" if committed_audio_path(data_dir, key).exists() else "missing"
                print(f"{lang} {phrase_id} {key}: {state}")
        if audio_dir.exists():
            keys = {speech_key(voice, lang, text) for lang, _, text in phrases}
            for path in sorted(audio_dir.glob("*.mp3")):
                if path.stem not in keys:
                    print(f"{path.name}: stale (safe to delete)")
        pending = [(lang, phrase_id, text) for lang, phrase_id, text in phrases if not committed_audio_path(data_dir, speech_key(voice, lang, text)).exists()]
        by_lang = {lang: sum(1 for item in pending if item[0] == lang) for lang in LANG_CODES}
        print(f"Not yet generated: {len(pending)} of {len(phrases)} ({', '.join(f'{n} {lang}' for lang, n in by_lang.items())})")
        print(f"Dry run: {len(fixed)} fixed + {len(demo)} demo line(s) = {len(phrases)} total; nothing written.")
        return 0

    generated, skipped, failed = asyncio.run(
        _generate(voice, phrases, audio_dir, settings.sarvam_api_key.strip(), transport, args.force)
    )
    now = clock.now_iso()
    if wants_pin and not failed:
        voice = voice.model_copy(update={"pinned": True, "pinned_at": now})
        save_voice_config(data_dir, voice)
        print(f"Pinned speakers in voice.json: en {voice.speakers['en']}, hi {voice.speakers['hi']}")
    manifest = _write_manifest(voice, phrases, data_dir, now)
    _report_stale(audio_dir, manifest)
    write_probe_block(
        Path(args.probes_file),
        "voice",
        render_block(voice, generated, skipped, failed, now, wants_pin and not failed),
    )
    print(f"Generated {generated}, skipped {skipped}, failed {failed}. Wrote {args.probes_file}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
