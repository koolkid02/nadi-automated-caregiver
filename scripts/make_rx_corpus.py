"""Build the synthetic prescription corpus for the OCR bench: data/eval/rx_corpus/ (images, one PDF set, truth JSON).

Everything is made up here: no real patient, clinic or doctor (names and numbers are invented). Seeded, so
a second run writes the same files. Run:

    DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib uv run --no-project --python 3.11 --with pillow==13.0.0 \
        python scripts/make_rx_corpus.py

Hindi needs libraqm for correct Devanagari shaping (macOS: `brew install fribidi` and the DYLD variable above;
Debian: `apt-get install libraqm0`). Without it the Hindi cases are skipped and the script says so.

Handwriting style: there is no open-license handwriting font available offline here, so the "handwritten" cases
use handwriting-style fonts that ship with macOS (Bradley Hand, Apple Chancery, Snell Roundhand, Savoye LET,
Brush Script, Noteworthy, Marker Felt), drawn glyph by glyph with random baseline, slant and size jitter. They are
a stand-in for real handwriting and are much easier than it (see docs/OCR_BENCH.md). Those fonts are Apple's:
only the rendered pixels are committed, never the font files.

Each case writes <id>.png|jpg|pdf and <id>.json:
    {"id", "category", "file", "notes", "medicines": [{brand, strength, dose_count, pattern, food, duration_days}]}
A null means the paper does not state it. The user's real-style sample is copied in as `real_citycare`.
"""

from __future__ import annotations

import io
import json
import math
import random
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "eval" / "rx_corpus"
SAMPLE = Path("/private/tmp/claude-501/-Users-yash-WisprFlow-Challenge/e25bec8e-ac83-4f40-8482-34ada4c6dd56/images/4.png")
SYS = Path("/System/Library/Fonts")
SUP = SYS / "Supplemental"

FONTS = {
    "verdana": (SUP / "Verdana.ttf", 0), "verdana_b": (SUP / "Verdana Bold.ttf", 0),
    "arial": (SUP / "Arial.ttf", 0), "times": (SUP / "Times New Roman.ttf", 0),
    "georgia": (SUP / "Georgia.ttf", 0), "trebuchet": (SUP / "Trebuchet MS.ttf", 0),
    "courier": (SUP / "Courier New.ttf", 0),
    "bradley": (SUP / "Bradley Hand Bold.ttf", 0), "chancery": (SUP / "Apple Chancery.ttf", 0),
    "snell": (SUP / "SnellRoundhand.ttc", 0), "savoye": (SUP / "Savoye LET.ttc", 0),
    "brush": (SUP / "Brush Script.ttf", 0), "noteworthy": (SUP / "Noteworthy.ttc", 0),
    "markerfelt": (SYS / "MarkerFelt.ttc", 0), "devanagari": (SUP / "DevanagariMT.ttc", 0),
    "kohinoor": (SYS / "Kohinoor.ttc", 0),
}  # fmt: skip
HAND = {"bradley", "chancery", "snell", "savoye", "brush", "noteworthy", "markerfelt"}
_warned: set[str] = set()


def font(name: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path, index = FONTS[name]
    try:
        return ImageFont.truetype(str(path), size, index=index, layout_engine=ImageFont.Layout.RAQM if features.check("raqm") else ImageFont.Layout.BASIC)
    except OSError:
        if name not in _warned:
            _warned.add(name)
            print(f"warning: font {name} not found, using the Pillow default", file=sys.stderr)
        return ImageFont.load_default(size)


# -- the medicines -----------------------------------------------------------------------------------------------


def M(head, instr, right, brand, strength, dose, pattern, food, days):
    """Display strings plus the truth. Any truth value may be None (not written on the paper)."""
    return {
        "head": head, "instr": instr, "right": right,
        "truth": {"brand": brand, "strength": strength, "dose_count": dose, "pattern": pattern, "food": food, "duration_days": days},
    }  # fmt: skip


CASES: list[dict] = []


def case(cid, category, style, med_font, meds, *, notes="", header=True, lang="en", noise=None, base=None, fmt="png"):
    CASES.append(dict(id=cid, category=category, style=style, font=med_font, meds=meds, notes=notes, header=header, lang=lang, noise=noise, base=base, fmt=fmt))


# printed typed lists (one line per medicine)
P1 = [
    M("Tab. Paracetamol 500 mg", "1 tablet twice daily after food", "5 days", "Paracetamol", "500 mg", 1, "BD", "PC", 5),
    M("Tab. Pantoprazole 40 mg", "1 tablet once daily before breakfast", "7 days", "Pantoprazole", "40 mg", 1, "OD", "AC", 7),
    M("Tab. Cetirizine 10 mg", "1 tablet at night", "5 days", "Cetirizine", "10 mg", 1, "HS", None, 5),
    M("Tab. Metformin 500 mg", "1 tablet twice a day after meals", "30 days", "Metformin", "500 mg", 1, "BD", "PC", 30),
]
P2 = [
    M("Tab. Azithromycin 500 mg", "1 tablet once daily after food", "3 days", "Azithromycin", "500 mg", 1, "OD", "PC", 3),
    M("Cap. Omeprazole 20 mg", "1 capsule before breakfast", "14 days", "Omeprazole", "20 mg", 1, "OD", "AC", 14),
    M("Tab. Ondansetron 4 mg", "1 tablet three times a day", "2 days", "Ondansetron", "4 mg", 1, "TDS", None, 2),
]
P3 = [
    M("Tab. Atorvastatin 10 mg", "1 tablet at bedtime", "30 days", "Atorvastatin", "10 mg", 1, "HS", None, 30),
    M("Tab. Amlodipine 5 mg", "1 tablet once daily in the morning", "30 days", "Amlodipine", "5 mg", 1, "OD", None, 30),
    M("Tab. Telmisartan 40 mg", "1 tablet once daily", "30 days", "Telmisartan", "40 mg", 1, "OD", None, 30),
    M("Tab. Aspirin 75 mg", "1 tablet once daily after lunch", "30 days", "Aspirin", "75 mg", 1, "OD", "PC", 30),
    M("Tab. Folic Acid 5 mg", "1 tablet once daily", "30 days", "Folic Acid", "5 mg", 1, "OD", None, 30),
]
P4 = [
    M("Tab. Ibuprofen 400 mg", "1 tablet three times a day after food", "3 days", "Ibuprofen", "400 mg", 1, "TDS", "PC", 3),
    M("Tab. Levocetirizine 5 mg", "1 tablet at night", "5 days", "Levocetirizine", "5 mg", 1, "HS", None, 5),
    M("Tab. Montelukast 10 mg", "1 tablet at night", "5 days", "Montelukast", "10 mg", 1, "HS", None, 5),
]
P5 = [
    M("Tab. Losartan 50 mg", "1 tablet twice daily", "30 days", "Losartan", "50 mg", 1, "BD", None, 30),
    M("Tab. Glimepiride 1 mg", "1 tablet once daily before breakfast", "30 days", "Glimepiride", "1 mg", 1, "OD", "AC", 30),
    M("Tab. Clopidogrel 75 mg", "1 tablet once daily", "30 days", "Clopidogrel", "75 mg", 1, "OD", None, 30),
    M("Tab. Rosuvastatin 10 mg", "1 tablet at night", "30 days", "Rosuvastatin", "10 mg", 1, "HS", None, 30),
]
case("print_01", "printed_list", "list", "verdana", P1, notes="typed list, one line per medicine, instruction in words")
case("print_02", "printed_list", "list", "arial", P2, notes="typed list, Arial")
case("print_03", "printed_list", "list", "times", P3, notes="typed list, serif font, five medicines")
case("print_04", "printed_list", "list", "georgia", P4)
case("print_05", "printed_list", "list", "trebuchet", P5)

# clinic letterhead: name + strength, instruction beneath, (N days) on the right
L1 = [
    M("Paracetamol 650 mg", "Take 1 tablet three times a day after food", "(3 days)", "Paracetamol", "650 mg", 1, "TDS", "PC", 3),
    M("Amoxicillin 500 mg", "Take 1 tablet twice daily after food", "(5 days)", "Amoxicillin", "500 mg", 1, "BD", "PC", 5),
    M("Cetirizine 10 mg", "Take 1 tablet at night", "(5 days)", "Cetirizine", "10 mg", 1, "HS", None, 5),
]
L2 = [
    M("Azithromycin 500 mg", "Take 1 tablet once daily after food", "(3 days)", "Azithromycin", "500 mg", 1, "OD", "PC", 3),
    M("Pantoprazole 40 mg", "Take 1 tablet once daily before breakfast", "(7 days)", "Pantoprazole", "40 mg", 1, "OD", "AC", 7),
    M("Ondansetron 4 mg", "Take 1 tablet if needed for nausea", "(2 days)", "Ondansetron", "4 mg", 1, "SOS", None, 2),
]
L3 = [
    M("Metformin 500 mg", "Take 1 tablet twice daily after meals", "(30 days)", "Metformin", "500 mg", 1, "BD", "PC", 30),
    M("Atorvastatin 10 mg", "Take 1 tablet at bedtime", "(30 days)", "Atorvastatin", "10 mg", 1, "HS", None, 30),
    M("Amlodipine 5 mg", "Take 1 tablet once daily in the morning", "(30 days)", "Amlodipine", "5 mg", 1, "OD", None, 30),
]
L4 = [
    M("Ibuprofen 400 mg", "Take 1 tablet as needed for pain", "(3 days)", "Ibuprofen", "400 mg", 1, "SOS", None, 3),
    M("Doxycycline 100 mg", "Take 1 capsule twice daily after food", "(7 days)", "Doxycycline", "100 mg", 1, "BD", "PC", 7),
    M("Montelukast 10 mg", "Take 1 tablet at night", "(7 days)", "Montelukast", "10 mg", 1, "HS", None, 7),
]
case("letter_01", "letterhead", "letterhead", "verdana", L1, notes="printed letterhead, name line + instruction line beneath + (N days)")
case("letter_02", "letterhead", "letterhead", "arial", L2)
case("letter_03", "letterhead", "letterhead", "trebuchet", L3)
case("letter_04", "letterhead", "letterhead", "georgia", L4)

# handwriting-style fonts, same letterhead layout
for cid, fname, meds in (("hand_01", "bradley", L1), ("hand_02", "chancery", L2), ("hand_03", "snell", L3), ("hand_04", "noteworthy", L4), ("hand_05", "markerfelt", L1)):
    case(cid, "handwriting_font", "letterhead", fname, meds, notes=f"handwriting-style font ({fname}) with per-glyph jitter; a stand-in, easier than real handwriting")
case("hand_06", "handwriting_font", "letterhead", "savoye", L3, notes="thin copperplate-style font (hard for OCR)")
case("hand_07", "handwriting_font", "letterhead", "brush", L2, notes="brush-script font (hard for OCR)")

# Indian shorthand
S1 = [
    M("Tab. Dolo 650", "1-0-1 after food", "x 5 days", "Dolo 650", "650 mg", None, "1-0-1", "PC", 5),
    M("Tab. Pan 40", "1-0-0 before breakfast", "x 10 days", "Pan 40", "40 mg", None, "1-0-0", "AC", 10),
    M("Tab. Cetzine 10", "0-0-1", "x 5 days", "Cetzine 10", "10 mg", None, "0-0-1", None, 5),
    M("Tab. Glycomet 500", "1-0-1 PC", "x 30 days", "Glycomet 500", "500 mg", None, "1-0-1", "PC", 30),
]
S2 = [
    M("Tab. Paracetamol 500 mg", "BD PC", "x 3 days", "Paracetamol", "500 mg", None, "BD", "PC", 3),
    M("Tab. Azithromycin 500 mg", "OD AC", "x 3 days", "Azithromycin", "500 mg", None, "OD", "AC", 3),
    M("Tab. Ondansetron 4 mg", "TDS", "x 2 days", "Ondansetron", "4 mg", None, "TDS", None, 2),
    M("Tab. Atorvastatin 20 mg", "HS", "x 30 days", "Atorvastatin", "20 mg", None, "HS", None, 30),
]
S3 = [
    M("Tab. Combiflam", "SOS", "", "Combiflam", None, None, "SOS", None, None),
    M("Tab. Telma 40", "1-0-0", "x 30 days", "Telma 40", "40 mg", None, "1-0-0", None, 30),
    M("Cap. Omez 20", "1-0-0 AC", "x 14 days", "Omez 20", "20 mg", None, "1-0-0", "AC", 14),
    M("Tab. Ecosprin 75", "0-1-0 PC", "x 30 days", "Ecosprin 75", "75 mg", None, "0-1-0", "PC", 30),
    M("Tab. Shelcal 500", "1-0-1", "x 60 days", "Shelcal 500", "500 mg", None, "1-0-1", None, 60),
]
S4 = [
    M("Tab. Thyronorm 50", "1-0-0 AC", "x 90 days", "Thyronorm 50", "50 mcg", None, "1-0-0", "AC", 90),
    M("Tab. Amaryl 1", "1-0-0 before breakfast", "x 30 days", "Amaryl 1", "1 mg", None, "1-0-0", "AC", 30),
    M("Tab. Losar 50", "1-0-1", "x 30 days", "Losar 50", "50 mg", None, "1-0-1", None, 30),
    M("Tab. Rosuvas 10", "0-0-1", "x 30 days", "Rosuvas 10", "10 mg", None, "0-0-1", None, 30),
]
case("short_01", "shorthand", "list", "verdana", S1, notes="1-0-1 style codes, brand names with strength in the name")
case("short_02", "shorthand", "list", "arial", S2, notes="BD / OD / TDS / HS letter codes with AC / PC")
case("short_03", "shorthand", "list", "trebuchet", S3, notes="SOS and positional codes, brand without a strength (Combiflam)")
case("short_04", "shorthand", "list", "bradley", S4, notes="shorthand in a handwriting-style font")

# Hindi / Devanagari instruction lines (brand names stay in Latin script, as on Indian prescriptions)
H1 = [
    M("Tab. Dolo 650", "सुबह शाम खाने के बाद", "5 दिन", "Dolo 650", "650 mg", None, "BD", "PC", 5),
    M("Tab. Pan 40", "सुबह खाली पेट", "10 दिन", "Pan 40", "40 mg", None, "OD", "AC", 10),
    M("Tab. Cetzine 10", "रात को", "5 दिन", "Cetzine 10", "10 mg", None, "HS", None, 5),
]
H2 = [
    M("Tab. Glycomet 500", "1 गोली दिन में दो बार खाने के बाद", "30 दिन", "Glycomet 500", "500 mg", 1, "BD", "PC", 30),
    M("Tab. Telma 40", "1 गोली सुबह", "30 दिन", "Telma 40", "40 mg", 1, "OD", None, 30),
    M("Tab. Atorva 10", "1 गोली रात को", "30 दिन", "Atorva 10", "10 mg", 1, "HS", None, 30),
]
H3 = [
    M("Tab. Azithromycin 500 mg", "दिन में एक बार खाने के बाद", "3 दिन", "Azithromycin", "500 mg", None, "OD", "PC", 3),
    M("Tab. Ondem 4", "दिन में तीन बार", "2 दिन", "Ondem 4", "4 mg", None, "TDS", None, 2),
    M("Tab. Limcee 500", "सुबह शाम", "2 हफ्ते", "Limcee 500", "500 mg", None, "BD", None, 14),
]
case("hindi_01", "hindi", "list", "devanagari", H1, notes="Latin brand + Devanagari instruction", lang="hi")
case("hindi_02", "hindi", "list", "kohinoor", H2, notes="Devanagari with a numeric dose", lang="hi")
case("hindi_03", "hindi", "letterhead", "devanagari", H3, notes="letterhead layout, Devanagari instruction beneath", lang="hi")

# two columns
T1 = [
    M("Tab. Dolo 650", "1-0-1 after food x 5 days", "", "Dolo 650", "650 mg", None, "1-0-1", "PC", 5),
    M("Tab. Pan 40", "1-0-0 before breakfast x 7 days", "", "Pan 40", "40 mg", None, "1-0-0", "AC", 7),
    M("Tab. Cetzine 10", "0-0-1 x 5 days", "", "Cetzine 10", "10 mg", None, "0-0-1", None, 5),
    M("Tab. Azithromycin 500 mg", "OD after food x 3 days", "", "Azithromycin", "500 mg", None, "OD", "PC", 3),
    M("Tab. Montair LC", "0-0-1 x 7 days", "", "Montair LC", None, None, "0-0-1", None, 7),
    M("Tab. Ondem 4", "TDS x 2 days", "", "Ondem 4", "4 mg", None, "TDS", None, 2),
]
case("twocol_01", "two_column", "twocol", "verdana", T1, notes="six medicines in two columns, read row by row by a line-based OCR")
case("twocol_02", "two_column", "twocol", "bradley", T1[:4], notes="two columns, handwriting-style font")

# noisy variants of other cases
case("noisy_rot_pos", "noisy", "list", "verdana", P1, base="print_01", noise="rot+5")
case("noisy_rot_neg", "noisy", "letterhead", "verdana", L1, base="letter_01", noise="rot-5")
case("noisy_blur", "noisy", "letterhead", "arial", L2, base="letter_02", noise="blur")
case("noisy_jpeg", "noisy", "list", "arial", S2, base="short_02", noise="jpeg", fmt="jpg")
case("noisy_lowcontrast", "noisy", "letterhead", "bradley", L1, base="hand_01", noise="lowcontrast")
case("noisy_shadow", "noisy", "list", "verdana", S1, base="short_01", noise="shadow")
case("noisy_phone", "noisy", "letterhead", "georgia", L4, base="letter_04", noise="phone", fmt="jpg", notes="rotation + shadow + blur + JPEG: a bad phone photo")
case("noisy_hindi", "noisy", "list", "devanagari", H1, base="hindi_01", noise="phone", lang="hi", fmt="jpg")

# PDFs
case("pdf_text_01", "pdf_text", "pdf", "helvetica", P1, notes="PDF with a text layer (written by hand, Helvetica)", fmt="pdf")
case("pdf_text_02", "pdf_text", "pdf", "helvetica", S2, notes="PDF with a text layer, shorthand", fmt="pdf")
case("pdf_scan_01", "pdf_scan", "letterhead", "verdana", L3, notes="PDF holding only a page image (no text layer): needs render + OCR", fmt="pdf_scan")


# -- drawing -----------------------------------------------------------------------------------------------------

INK = (24, 34, 120)
BLACK = (28, 28, 34)
PAPER = (251, 251, 249)


def draw_text(img: Image.Image, xy, text: str, fnt, fill, hand: bool, rng: random.Random) -> None:
    d = ImageDraw.Draw(img)
    x, y = xy
    if not hand:
        if getattr(fnt, "size", 0) and any(k in fnt.getname()[0] for k in ("Devanagari", "Kohinoor")):
            # Devanagari fonts here have no Latin glyphs: draw each script run with its own font
            latin = font("verdana", int(fnt.size))
            runs: list[tuple[str, bool]] = []
            for ch in text:
                dev = "\u0900" <= ch <= "\u097f" or (ch == " " and runs and runs[-1][1])
                if runs and runs[-1][1] == dev:
                    runs[-1] = (runs[-1][0] + ch, dev)
                else:
                    runs.append((ch, dev))
            for run, dev in runs:
                use = fnt if dev else latin
                d.text((x, y + (0 if dev else 4)), run, font=use, fill=fill)
                x += use.getlength(run)
            return
        d.text((x, y), text, font=fnt, fill=fill)
        return
    # glyph by glyph: a little baseline wander and per-glyph rotation, like a quick hand
    for ch in text:
        if ch == " ":
            x += fnt.getlength("n") * 0.6
            continue
        w = int(fnt.getlength(ch)) + 12
        tile = Image.new("RGBA", (w + 20, int(fnt.size * 1.8)), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((10, 10), ch, font=fnt, fill=fill + (255,))
        tile = tile.rotate(rng.uniform(-5, 5), resample=Image.BICUBIC, expand=False)
        img.paste(tile, (int(x - 10), int(y - 10 + rng.uniform(-3, 3))), tile)
        x += fnt.getlength(ch) * rng.uniform(0.94, 1.04)


def text_width(fnt, text: str) -> float:
    return fnt.getlength(text)


def render_page(c: dict, rng: random.Random) -> Image.Image:
    style = c["style"]
    hand = c["font"] in HAND
    med_fill = INK if hand else BLACK
    img = Image.new("RGB", (1536, 1024 if style != "list" else 900), PAPER)
    d = ImageDraw.Draw(img)
    sans, sans_b = font("verdana", 30), font("verdana_b", 30)
    if c["header"]:
        if style == "letterhead":
            d.text((90, 28), "Greenview Clinic", font=font("verdana_b", 52), fill=(40, 60, 140))
            d.text((92, 92), "General Medicine & Family Care", font=font("verdana", 28), fill=(60, 80, 150))
            d.text((1010, 30), "45, Lake Road, Pune - 411001", font=font("verdana", 28), fill=BLACK)
            d.text((1010, 74), "+91 20 5550 0123", font=font("verdana", 28), fill=BLACK)
            d.line((70, 150, 1470, 150), fill=(40, 60, 140), width=2)
            d.text((80, 175), "Patient Name:", font=sans_b, fill=BLACK)
            d.text((330, 175), "Asha Verma", font=sans, fill=BLACK)
            d.text((80, 220), "Age / Sex:", font=sans_b, fill=BLACK)
            d.text((330, 220), "58 years / Female", font=sans, fill=BLACK)
            d.text((1090, 175), "Date:", font=sans_b, fill=BLACK)
            d.text((1210, 175), "12 Mar 2026", font=sans, fill=BLACK)
            d.text((1090, 220), "Patient ID:", font=sans_b, fill=BLACK)
            d.text((1270, 220), "GV20931", font=sans, fill=BLACK)
            d.line((70, 275, 1470, 275), fill=(40, 60, 140), width=2)
            d.text((75, 300), "Rx", font=font("times", 90), fill=(40, 60, 140))
        else:
            d.text((70, 30), "Greenview Clinic, 45 Lake Road, Pune", font=font("verdana_b", 34), fill=BLACK)
            d.text((70, 82), "Patient: Asha Verma    Age: 58    Date: 12 Mar 2026", font=sans, fill=BLACK)
            d.line((60, 135, 1480, 135), fill=BLACK, width=2)
            d.text((70, 150), "Rx", font=font("times", 64), fill=BLACK)
    big, small = font(c["font"], 46 if style == "letterhead" else 40), font(c["font"], 36 if style == "letterhead" else 34)
    big_lat, small_lat = big, small
    meds = c["meds"]
    if style == "letterhead":
        y = 340
        for i, m in enumerate(meds, 1):
            draw_text(img, (215, y + 6), f"{i}.", big_lat, med_fill, hand, rng)
            draw_text(img, (290, y), m["head"], big_lat, med_fill, hand, rng)
            draw_text(img, (320, y + 60), m["instr"], small, med_fill, hand, rng)
            if m["right"]:
                draw_text(img, (1250, y + 20), m["right"], small, med_fill, hand, rng)
            y += 140
        d.text((75, 830), "Advice:", font=font("verdana_b", 30), fill=BLACK)
        d.text((110, 872), "• Rest and drink plenty of water.", font=sans, fill=BLACK)
        d.text((110, 914), "• Follow up if symptoms persist beyond 5 days.", font=sans, fill=BLACK)
        d.text((930, 850), "Dr. Meera Nair", font=font("verdana_b", 32), fill=BLACK)
        d.text((930, 900), "MBBS, MD (Internal Medicine)", font=font("verdana", 26), fill=BLACK)
        d.text((930, 940), "Reg. No. MMC 45120", font=font("verdana", 26), fill=BLACK)
    elif style == "list":
        y = 240
        for i, m in enumerate(meds, 1):
            parts = [f"{i}. {m['head']}", m["instr"], m["right"]]
            line = "   ".join(p for p in parts if p)
            draw_text(img, (70, y), line, big_lat, med_fill, hand, rng)
            y += 95
    elif style == "twocol":
        cols = [(70, 240), (800, 240)]
        for i, m in enumerate(meds):
            col, row = i % 2, i // 2
            x, y = cols[col][0], cols[col][1] + row * 170
            draw_text(img, (x, y), f"{i + 1}. {m['head']}", big, med_fill, hand, rng)
            draw_text(img, (x + 40, y + 55), m["instr"], small, med_fill, hand, rng)
    return img


# -- noise -------------------------------------------------------------------------------------------------------


def shadow(img: Image.Image, strength: float = 0.5) -> Image.Image:
    w, h = img.size
    grad = Image.linear_gradient("L").resize((w, h)).rotate(25, expand=False, fillcolor=255)
    grad = grad.point(lambda v: int(255 * (1 - strength * (v / 255))))
    dark = Image.new("RGB", img.size, (0, 0, 0))
    return Image.composite(img, dark, grad)


def apply_noise(img: Image.Image, kind: str, rng: random.Random) -> Image.Image:
    if kind.startswith("rot"):
        angle = float(kind[3:])
        return img.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=PAPER)
    if kind == "blur":
        return img.filter(ImageFilter.GaussianBlur(2.0))
    if kind == "lowcontrast":
        gray = Image.new("RGB", img.size, (170, 170, 170))
        return Image.blend(img, gray, 0.62)
    if kind == "shadow":
        return shadow(img, 0.55)
    if kind == "jpeg":
        return img  # compression happens when saving (quality 15)
    if kind == "phone":
        out = img.rotate(3.5, resample=Image.BICUBIC, expand=True, fillcolor=(200, 200, 195))
        out = shadow(out, 0.5).filter(ImageFilter.GaussianBlur(1.4))
        return out
    return img


# -- PDF (hand-written, text layer) ------------------------------------------------------------------------------


def text_pdf(lines: list[str]) -> bytes:
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream = ["BT", "/F1 12 Tf", "14 TL", "56 790 Td"]
    for line in lines:
        stream.append(f"({esc(line)}) Tj T*")
    stream.append("ET")
    content = "\n".join(stream).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def pdf_lines(c: dict) -> list[str]:
    lines = ["Greenview Clinic, 45 Lake Road, Pune - 411001", "Patient: Asha Verma   Age: 58   Date: 12 Mar 2026", "Rx", ""]
    for i, m in enumerate(c["meds"], 1):
        lines.append(" ".join(p for p in (f"{i}. {m['head']}", m["instr"], m["right"]) if p))
    lines += ["", "Advice:", "- Rest and drink plenty of water.", "Dr. Meera Nair, Reg. No. MMC 45120"]
    return lines


# -- main --------------------------------------------------------------------------------------------------------


def write_case(c: dict, seed_offset: int) -> None:
    rng = random.Random(1000 + seed_offset)
    fmt = c["fmt"]
    base = OUT / c["id"]
    if fmt == "pdf":
        base.with_suffix(".pdf").write_bytes(text_pdf(pdf_lines(c)))
        fname = f"{c['id']}.pdf"
    else:
        # a noisy variant re-renders the same layout as its base, then degrades it
        img = render_page(c, rng)
        if c["noise"]:
            img = apply_noise(img, c["noise"], rng)
        if fmt == "jpg":
            img.save(base.with_suffix(".jpg"), "JPEG", quality=15)
            fname = f"{c['id']}.jpg"
        elif fmt == "pdf_scan":
            img.save(base.with_suffix(".pdf"), "PDF", resolution=150.0)
            fname = f"{c['id']}.pdf"
        else:
            img.save(base.with_suffix(".png"), "PNG", optimize=True)
            fname = f"{c['id']}.png"
    truth = {
        "id": c["id"], "category": c["category"], "file": fname, "notes": c["notes"], "lang": c["lang"],
        "noise": c["noise"], "medicines": [m["truth"] for m in c["meds"]],
    }  # fmt: skip
    (OUT / f"{c['id']}.json").write_text(json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    hindi_ok = features.check("raqm")
    if not hindi_ok:
        print("warning: libraqm is missing, Hindi cases are skipped (see the script docstring)", file=sys.stderr)
    written = 0
    for i, c in enumerate(CASES):
        if c["lang"] == "hi" and not hindi_ok:
            continue
        write_case(c, i)
        written += 1
    if SAMPLE.exists():
        shutil.copyfile(SAMPLE, OUT / "real_citycare.png")
        truth = {
            "id": "real_citycare", "category": "real_style", "file": "real_citycare.png", "lang": "en", "noise": None,
            "notes": "the user's real-style sample (CityCare Clinic letterhead, handwriting-style meds), not generated here",
            "medicines": [
                {"brand": "Paracetamol", "strength": "500 mg", "dose_count": 1, "pattern": "SOS", "food": None, "duration_days": 5},
                {"brand": "Amoxicillin", "strength": "500 mg", "dose_count": 1, "pattern": "BD", "food": "PC", "duration_days": 5},
                {"brand": "Cetirizine", "strength": "10 mg", "dose_count": 1, "pattern": "HS", "food": None, "duration_days": 5},
            ],
        }  # fmt: skip
        (OUT / "real_citycare.json").write_text(json.dumps(truth, indent=2) + "\n", encoding="utf-8")
        written += 1
    else:
        print(f"note: the real sample {SAMPLE} is not on this machine; keeping the committed copy", file=sys.stderr)
    print(f"wrote {written} cases to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
