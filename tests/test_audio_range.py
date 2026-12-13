"""A player asking for bytes past the end of a recorded line gets the whole file, not a 416 it would retry forever."""
from pathlib import Path


def a_committed_key():
    return sorted(p.stem for p in (Path(__file__).resolve().parents[1] / "data" / "audio").glob("*.mp3"))[0]


def test_a_range_past_the_end_is_served_whole(client):
    key = a_committed_key()
    full = client.get(f"/audio/{key}.mp3")
    assert full.status_code == 200 and full.content
    past = client.get(f"/audio/{key}.mp3", headers={"Range": f"bytes={len(full.content) + 1000}-"})
    assert past.status_code == 200 and past.content == full.content


def test_a_normal_range_is_still_partial(client):
    key = a_committed_key()
    part = client.get(f"/audio/{key}.mp3", headers={"Range": "bytes=0-9"})
    assert part.status_code == 206 and len(part.content) == 10
