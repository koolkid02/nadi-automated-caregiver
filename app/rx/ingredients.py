"""Canonical ingredient names for the duplicate-ingredient caution (CONF-07).

Two medicines "share" an ingredient when the same canonical lowercase name appears in
both, whatever the brand or strength. Names come from drugs.csv `generic_ingredients`.
"""

import re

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


ALLOWED_INGREDIENTS: frozenset[str] = frozenset()  # stub for the RED step


class SharedIngredient:  # pragma: no cover - replaced in GREEN
    pass


def shared_ingredients(items):
    raise NotImplementedError
