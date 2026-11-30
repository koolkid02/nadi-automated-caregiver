"""Canonical ingredient names for the duplicate-ingredient caution (CONF-07).

Two medicines "share" an ingredient when the same canonical lowercase name appears in
both, whatever the brand or strength. Names come from drugs.csv `generic_ingredients`.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

_PARENS = re.compile(r"\([^)]*\)")
_FIRST_DIGIT = re.compile(r"\d")


def ingredient_names(generic_ingredients: str) -> tuple[str, ...]:
    """"ibuprofen 400 mg + paracetamol 325 mg" -> ("ibuprofen", "paracetamol")."""
    names: list[str] = []
    for part in generic_ingredients.split("+"):
        part = _PARENS.sub(" ", part)
        match = _FIRST_DIGIT.search(part)
        if match:
            part = part[: match.start()]
        name = " ".join(part.casefold().split()).rstrip(" .,;:-")
        if name:
            names.append(name)
    return tuple(names)


# One canonical lowercase INN per ingredient, typed out by hand (not derived from drugs.csv) so a
# typo in drugs.csv cannot silently create a second name for one ingredient and hide a duplicate
# (PITFALLS P4). tests/test_matcher.py pins this set equal to what drugs.csv produces.
ALLOWED_INGREDIENTS: frozenset[str] = frozenset(
    {
        "acarbose", "aceclofenac", "ambroxol", "amlodipine", "amoxicillin", "ascorbic acid",
        "aspirin", "atorvastatin", "azithromycin", "bisoprolol", "calcium carbonate",
        "cefixime", "cetirizine", "cholecalciferol", "ciprofloxacin", "clavulanic acid",
        "clopidogrel", "dicyclomine", "domperidone", "escitalopram", "fexofenadine",
        "glimepiride", "guaifenesin", "hydrochlorothiazide", "ibuprofen", "insulin glargine",
        "levocetirizine", "levosalbutamol", "levothyroxine", "losartan", "mefenamic acid",
        "metformin", "metoprolol", "montelukast", "omeprazole", "ondansetron", "pantoprazole",
        "paracetamol", "rabeprazole", "rosuvastatin", "serratiopeptidase", "telmisartan",
        "vildagliptin",
        "allopurinol",
        "alprazolam",
        "atenolol",
        "cefuroxime",
        "clonazepam",
        "cyanocobalamin",
        "diclofenac",
        "doxycycline",
        "esomeprazole",
        "etofylline",
        "etoricoxib",
        "famotidine",
        "febuxostat",
        "ferrous ascorbate",
        "ferrous fumarate",
        "ferrous sulphate",
        "folic acid",
        "furosemide",
        "gabapentin",
        "gliclazide",
        "levetiracetam",
        "methylcobalamin",
        "metronidazole",
        "multivitamin",
        "naproxen",
        "pioglitazone",
        "prednisolone",
        "pregabalin",
        "pyridoxine",
        "ranitidine",
        "salbutamol",
        "sertraline",
        "sitagliptin",
        "sodium valproate",
        "spironolactone",
        "theophylline",
        "thiamine",
        "tramadol",
        "vitamin b complex",
        "zinc sulphate",
    }
)  # fmt: skip


@dataclass(frozen=True)
class SharedIngredient:
    ingredient: str
    medicine_ids: tuple[str, ...]


def shared_ingredients(items: Iterable[tuple[str, str]]) -> list[SharedIngredient]:
    """Ingredients that appear in two or more different medicines.

    `items` are (medicine_id, generic_ingredients text). Order follows first appearance, and
    the same medicine id listed twice never counts as a duplicate of itself.
    """
    by_ingredient: dict[str, list[str]] = {}
    for medicine_id, text in items:
        for name in ingredient_names(text):
            ids = by_ingredient.setdefault(name, [])
            if medicine_id not in ids:
                ids.append(medicine_id)
    return [SharedIngredient(name, tuple(ids)) for name, ids in by_ingredient.items() if len(ids) >= 2]
