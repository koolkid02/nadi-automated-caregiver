"""A meal time read from what the patient said or typed (plan 02.1-06, D-06, D-10).

`parse_meal_time(text, meal, lexicon)` is pure and deterministic: no clock, no file, no database, no network and no
model. It reads the time words of English, Hindi and Hinglish, romanised and in Devanagari ("8:30", "aath baje",
"saadhe aath", "sava aath", "paune aath", "dopahar ek baje", "dedh baje", "half past eight", "साढ़े आठ").

Without am, pm or a day word, the meal being asked decides which reading of the hour is meant: only a time inside
the meal's window counts (breakfast 05:00-11:00, lunch 11:00-16:00, dinner 17:00-23:00, bedtime 19:00-02:00), so
"8" is 08:00 at breakfast and 20:00 at dinner. The answer is "HH:MM" or None. None is what it says when nothing, or
more than one time, is read, when the time is outside the window, or when the answer is not plainly a time at all
("I do not know", "8 or 9", "not 8"): a time that cannot be read is never guessed, and the patient can always tap one.
"""

import re
from typing import Any

from app.rx.utterance import normalise, numbers

__all__ = ["MEAL_WINDOWS", "parse_meal_time"]

_DAY = 24 * 60
MEAL_WINDOWS: dict[str, tuple[tuple[int, int], ...]] = {
    "breakfast": ((5 * 60, 11 * 60),),
    "lunch": ((11 * 60, 16 * 60),),
    "dinner": ((17 * 60, 23 * 60),),
    "bedtime": ((19 * 60, _DAY - 1), (0, 2 * 60)),
}
_MAX_CHARS = 200
_COLON = re.compile(r"(\d)\s*:\s*(\d)")  # "8:30" is read as "8.30"
_HOUR_MINUTE = re.compile(r"^(\d{1,2})\.(\d{2})$")
_MINUTE_WORDS = frozenset({10, 15, 20, 25, 30, 35, 40, 45, 50, 55})  # "eight thirty", "8 30"
_PREFIX_OPS = ("half_past", "quarter_past", "quarter_to", "sava", "paune")
_PARTS = ("am", "noon", "pm", "night")
_MARKERS = ("baje", *_PREFIX_OPS, *_PARTS)


def _tokens(text: str) -> list[str]:
    """Normalised words. A dot inside a word stays ("8.30"); a hyphen separates words."""
    words = (word.strip("-./") for word in re.split(r"[\s\-]+", normalise(_COLON.sub(r"\1.\2", text[:_MAX_CHARS]))))
    return [word for word in words if word]


def _phrases(words: list[str]) -> list[tuple[str, ...]]:
    """Each listed word or phrase as its normalised tokens, longest first."""
    found = {tuple(_tokens(word)) for word in words}
    return sorted((phrase for phrase in found if phrase), key=lambda phrase: -len(phrase))


def _find(tokens: list[str], used: list[bool], phrases: list[tuple[str, ...]]) -> list[tuple[int, int]]:
    """Where the phrases occur in the unused tokens, left to right; the tokens found are marked used."""
    spans: list[tuple[int, int]] = []
    for start in range(len(tokens)):
        for phrase in phrases:
            end = start + len(phrase)
            if end <= len(tokens) and tuple(tokens[start:end]) == phrase and not any(used[start:end]):
                for index in range(start, end):
                    used[index] = True
                spans.append((start, end))
                break
    return spans


def _candidates(hour: int, minute: int, part: str | None) -> list[int]:
    """Every minute of the day this hour and minute can mean, given an am, noon, pm or night word (or none)."""
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        return []
    if hour == 0 or hour > 12:  # a 24-hour reading: a day word may only agree with it
        if (hour > 12 and part == "am") or (hour == 0 and part in ("pm", "noon")):
            return []
        return [hour * 60 + minute]
    if part is None:
        return [(hour % 12) * 60 + minute, (hour % 12 + 12) * 60 + minute]
    if part == "am":
        return [(hour % 12) * 60 + minute]
    if part == "noon":  # dopahar, afternoon: 12 is noon, 1 to 6 are the afternoon, 7 to 11 stay as said
        return [(hour + 12 if hour < 7 else hour) * 60 + minute]
    if part == "pm":
        return [(12 if hour == 12 else hour + 12) * 60 + minute]
    # night: 12 is midnight, 1 to 5 are after midnight, 6 to 11 are the evening
    return [(0 if hour == 12 else hour if hour < 6 else hour + 12) * 60 + minute]


def _in_window(minutes: int, windows: tuple[tuple[int, int], ...]) -> bool:
    return any(start <= minutes <= end for start, end in windows)


def _events(rest: list[str], lexicon: dict[str, Any], saadhe: frozenset[str]) -> list[dict[str, Any]]:
    """Every clock reading in the tokens, in order: {hour, minute, start, end} (hour None when it is not a valid hour)."""
    events: list[dict[str, Any]] = []
    for start, token in enumerate(rest):
        match = _HOUR_MINUTE.match(token)
        if match:
            events.append({"hour": int(match[1]), "minute": int(match[2]), "start": start, "end": start + 1, "hm": True})
            rest[start] = "_"
    for value, (start, end) in numbers(rest, lexicon):
        whole = float(value).is_integer()
        if not whole and not (rest[start] in saadhe and float(value) * 2 % 1 == 0):
            events.append({"hour": None, "minute": 0, "start": start, "end": end})  # "8.5": never guessed
        elif not whole:
            events.append({"hour": int(value), "minute": 30, "start": start, "end": end, "said": True})
        else:
            events.append({"hour": int(value), "minute": 0, "start": start, "end": end})
    events.sort(key=lambda event: event["start"])
    merged: list[dict[str, Any]] = []
    for event in events:  # "eight thirty", "8 30": an hour straight followed by 10, 15, ... 55
        last = merged[-1] if merged else None
        if (
            last is not None
            and last["end"] == event["start"]
            and last["minute"] == 0
            and not last.get("said")
            and "hm" not in last
            and "hm" not in event
            and last["hour"] is not None
            and event["hour"] in _MINUTE_WORDS
            and event["minute"] == 0
        ):
            last["minute"], last["end"] = event["hour"], event["end"]
        else:
            merged.append(event)
    return merged


def _no(why: list[str] | None, reason: str) -> None:
    """None, after noting why (only when the caller passed a list: the debug trace asks, nothing else does)."""
    if why is not None:
        why.append(reason)
    return None


def parse_meal_time(text: str, meal: str, lexicon: dict[str, Any], why: list[str] | None = None) -> str | None:
    """The "HH:MM" the answer means for this meal, or None (nothing, more than one, outside the window, not a time)."""
    windows = MEAL_WINDOWS.get(meal)
    clock = lexicon.get("clock") if isinstance(lexicon, dict) else None
    if windows is None or not isinstance(clock, dict) or not isinstance(text, str):
        return _no(why, "no_window_or_lexicon_or_text")
    tokens = _tokens(text)
    if not tokens:
        return _no(why, "no_words")
    if set(tokens) & {t for word in lexicon.get("negation", ()) for t in _tokens(word)}:
        return _no(why, "negation_word")  # "not 8", "nahi": a rejection is not a time

    used = [False] * len(tokens)
    found: dict[str, list[tuple[int, int]]] = {}
    for key in (*_PREFIX_OPS, "baje", *_PARTS, "filler"):
        found[key] = _find(tokens, used, _phrases(clock[key]))
    half = lexicon.get("half", {})
    halves: list[dict[str, Any]] = []
    for amount, hour in (("1.5", 1), ("2.5", 2)):  # dedh baje, dhai baje
        for start, end in _find(tokens, used, _phrases(half.get(amount, []))):
            if end - start == 1:
                halves.append({"hour": hour, "minute": 30, "start": start, "end": end, "said": True})
            else:
                return _no(why, "fractional_hour_not_read")  # "one and a half": not read
    if any(_find(tokens, used, _phrases(half.get("0.5", [])))):
        return _no(why, "bare_half")  # "half", "aadha" on its own is not a time

    rest = ["_" if used[i] else token for i, token in enumerate(tokens)]
    saadhe = frozenset(t for word in lexicon.get("saadhe", ()) for t in _tokens(word))
    events = [*_events(rest, lexicon, saadhe), *halves]
    events.sort(key=lambda event: event["start"])

    for key in _PREFIX_OPS:  # "sava aath", "paune aath", "half past eight", "quarter to nine"
        for _start, end in found[key]:
            target = next((event for event in events if event["start"] == end), None)
            if target is None or target["hour"] is None or target["minute"] != 0 or target.get("said"):
                return _no(why, "prefix_word_without_plain_hour")
            hour = target["hour"]
            if key == "sava" or key == "quarter_past":
                target["minute"] = 15
            elif key == "half_past":
                target["minute"] = 30
            else:  # paune, quarter_to: a quarter to the hour is 45 minutes past the one before
                target["hour"], target["minute"] = (hour - 1 if hour > 1 else 12), 45
            target["said"] = True
    if len(events) != 1 or events[0]["hour"] is None:
        return _no(why, "not_exactly_one_time")
    event = events[0]

    parts = {key for key in _PARTS if found[key]}
    if len(parts) > 1:
        return _no(why, "two_parts_of_day")  # "subah ya shaam"
    part = next(iter(parts), None)

    marked = (
        any(found[key] for key in _MARKERS)
        or event.get("said")
        or event.get("hm")
        or bool(halves)
    )
    if not marked:
        # Only a bare number, such as "8" or "at 8 for breakfast", counts: anything else may not be about time at all.
        allowed = {t for word in lexicon.get("gap", ()) for t in _tokens(word)}
        allowed |= {t for words in lexicon.get("slots", {}).values() for word in words for t in _tokens(word)}
        for index, token in enumerate(rest):
            inside = event["start"] <= index < event["end"]
            if not inside and token != "_" and token not in allowed:
                return _no(why, "extra_words_around_bare_number")

    chosen = [m for m in _candidates(event["hour"], event["minute"], part) if _in_window(m, windows)]
    if len(chosen) != 1:
        return _no(why, "time_outside_meal_window_or_ambiguous")
    return f"{chosen[0] // 60:02d}:{chosen[0] % 60:02d}"
