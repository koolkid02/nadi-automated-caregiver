# Nadi sample prescriptions (fictional)

Three made-up prescriptions for the Nadi demo. Write or print them yourself, photograph them, and Nadi's Document AI probe records what Sarvam reads from each one. These are fictional: never use a real patient's prescription.

Header on all three (fictional):

- Clinic: "Sunrise Family Clinic"
- Doctor: "Dr. A. Rao, MBBS"
- Date: "25/11/2026"
- Patient: "Kamla Devi, 68 F"

No registration numbers, no phone numbers, no ID numbers.

## Sample 1 - Printed (`printed`)

Print the sheet at `data/samples/printable_printed.html` (open it in a browser, then print), then photograph the printed paper.

1. Tab. Dolo 650 - 1-0-1 - after food (PC) - x 5 days
2. Tab. Pan 40 - 1-0-0 - before breakfast (AC) - x 14 days
3. Tab. Combiflam - SOS for pain - after food (PC) - no duration (SOS)

Exercises: 1-0-1; AC vs PC; Combiflam (ibuprofen + paracetamol) shares paracetamol with Dolo 650 (duplicate-ingredient caution); SOS.

## Sample 2 - Neat handwriting (`neat`)

Write it clearly in pen.

1. Tab. Glycomet 500 - BD - after food - x 30 days
2. Tab. Telma 40 - OD - x 30 days (no food relation written)
3. Tab. Atorva 10 - HS - (no duration written)

Exercises: BD; OD; HS; a sound-alike pair (Glycomet 500 and Glucobay 50, listed in `sound_alike.csv`); a missing duration.

## Sample 3 - Messy handwriting (`messy`)

Write it fast, the way a busy OPD doctor would.

1. Tab. Augmentin 625 Duo - 1-1-1 - after food - x 5 days
2. Cap. Pan-D - 1-0-0 - before breakfast - x 7 days
3. Tab. Shelcal 500 - 0-0-1 - after food - x 30 days

Exercises: 1-1-1 (TDS); AC vs PC; a subset-name risk (Pan-D vs Pan 40); a capsule; hard handwriting.

## Making the photos

1. Paper and a pen. Use the printed sheet for sample 1.
2. Good light, no shadow across the page, the whole sheet in the frame, phone held straight above the paper.
3. Save as JPEG. On iPhone: Settings, Camera, Formats, choose "Most Compatible" so photos are JPEG, not HEIC.
4. Put the photos here (this folder is gitignored, because phone photos can carry GPS data):
   - `data/samples/raw/printed.jpg`
   - `data/samples/raw/neat.jpg`
   - `data/samples/raw/messy.jpg`

## Next commands

From the repo root, with `SARVAM_API_KEY` in your local `.env`:

```bash
# 1. Clean the photos: fix rotation, strip EXIF/GPS, shrink to at most 2000 px.
python scripts/prepare_samples.py        # or run it in the image, see below

# 2. Record what Sarvam Document AI reads from each sample (uses your key).
bash scripts/probes/run.sh scripts/probes/probe_docai.py
```

The probe writes `data/samples/fixtures/{printed,neat,messy}.json` and a GO or FALLBACK result into `.planning/phases/01-skeleton-demo-mode/01-PROBES.md`. The key is read from the environment and is never printed or stored.

To run the prepare step inside the image instead of on your machine:

```bash
bash scripts/probes/run.sh scripts/prepare_samples.py
```
