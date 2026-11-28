"""Closed-world brand matcher (stub for the RED step)."""

EXACT_MARGIN = 8
NEAR_AT = 80
PHONETIC_AT = 70


def normalise_brand(text):
    raise NotImplementedError


class Match:  # pragma: no cover - replaced in GREEN
    pass


class BrandMatcher:
    def __init__(self, ref):
        raise NotImplementedError
