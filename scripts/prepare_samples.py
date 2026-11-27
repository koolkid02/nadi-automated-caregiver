"""Turn raw phone photos of the sample prescriptions into clean JPEGs.

  python scripts/prepare_samples.py
  (or inside the image: bash scripts/probes/run.sh scripts/prepare_samples.py)

Reads  data/samples/raw/{printed,neat,messy}.jpg|.jpeg|.png  (gitignored)
Writes data/samples/{printed,neat,messy}.jpg

Each output is rotated upright (EXIF orientation applied), has NO metadata at
all (so no GPS or device info, threat T-01-10), is at most 2000 px on the long
edge and is saved as JPEG quality 85.
"""

import argparse
import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

SAMPLE_IDS = ("printed", "neat", "messy")
MAX_LONG_EDGE = 2000
JPEG_QUALITY = 85
READABLE_SUFFIXES = (".jpg", ".jpeg", ".png")
HEIC_SUFFIXES = (".heic", ".heif")
NEXT_STEP = "bash scripts/probes/run.sh scripts/probes/probe_docai.py"


@dataclass
class Prepared:
    sample_id: str
    status: str  # "ok" | "missing" | "skipped"
    message: str
    path: Path | None = None
    size: tuple[int, int] | None = None
    sha256: str | None = None


def _find_raw(raw_dir: Path, sample_id: str) -> Path | None:
    for suffix in READABLE_SUFFIXES + HEIC_SUFFIXES:
        for candidate in raw_dir.glob(f"{sample_id}.*"):
            if candidate.suffix.lower() == suffix:
                return candidate
    return None


def _prepare_one(source: Path, target: Path) -> tuple[tuple[int, int], str]:
    with Image.open(source) as opened:
        img = ImageOps.exif_transpose(opened)
        img = img.convert("RGB")
        long_edge = max(img.size)
        if long_edge > MAX_LONG_EDGE:
            scale = MAX_LONG_EDGE / long_edge
            img = img.resize(
                (max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                Image.LANCZOS,
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        # No exif= / icc_profile= argument: every metadata block, GPS included, is dropped.
        img.save(target, "JPEG", quality=JPEG_QUALITY)
        size = img.size
    return size, hashlib.sha256(target.read_bytes()).hexdigest()


def prepare(raw_dir: Path | str = "data/samples/raw", out_dir: Path | str = "data/samples") -> list[Prepared]:
    raw_dir, out_dir = Path(raw_dir), Path(out_dir)
    results: list[Prepared] = []
    for sample_id in SAMPLE_IDS:
        source = _find_raw(raw_dir, sample_id) if raw_dir.exists() else None
        if source is None:
            results.append(Prepared(sample_id, "missing", f"no raw photo found in {raw_dir}"))
            continue
        if source.suffix.lower() in HEIC_SUFFIXES:
            results.append(Prepared(sample_id, "skipped", f"{source.name}: convert to JPEG first"))
            continue
        target = out_dir / f"{sample_id}.jpg"
        try:
            size, digest = _prepare_one(source, target)
        except OSError as exc:
            results.append(Prepared(sample_id, "skipped", f"{source.name}: could not read image ({exc})"))
            continue
        results.append(Prepared(sample_id, "ok", f"{source.name} -> {target}", target, size, digest))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clean the raw sample photos.")
    parser.add_argument("--raw-dir", default="data/samples/raw")
    parser.add_argument("--out-dir", default="data/samples")
    args = parser.parse_args(argv)

    results = prepare(args.raw_dir, args.out_dir)
    for r in results:
        if r.status == "ok" and r.size and r.sha256:
            print(f"{r.sample_id}: ok {r.size[0]}x{r.size[1]} sha256={r.sha256[:12]} ({r.message})")
        else:
            print(f"{r.sample_id}: {r.status} - {r.message}")
    if any(r.status == "ok" for r in results):
        print(f"Next: {NEXT_STEP}")
        return 0
    print("Nothing prepared. Put photos in data/samples/raw/ (see data/samples/SAMPLE_SCRIPTS.md).")
    return 1


if __name__ == "__main__":
    sys.exit(main())
