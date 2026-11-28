"""Typed corrections, adding a missed medicine and removing a wrong one (plan 02-06, CONF-03, CONF-06, D-04, D-15).

Runs through the API on the printed sample with the app clock at Sat 28 Nov 2026 15:00 IST (rx_client).
"""

import pytest

from app.db.connection import connect


def start(client, sample="printed"):
    res = client.post(f"/api/rx/sample/{sample}")
    assert res.status_code == 200, res.text
    return res.json()


def answer(client, turn, value, type="choice"):
    res = client.post(
        f"/api/rx/{turn['prescription_id']}/answer",
        json={"type": type, "value": value, "medicine_id": turn["awaiting"]["medicine_id"], "expected_version": turn["version"]},
    )
    assert res.status_code == 200, res.text
    return res.json()


def edit(client, turn, medicine_id, fields, version=None):
    return client.post(
        f"/api/rx/{turn['prescription_id']}/medicines/{medicine_id}/edit",
        json={"fields": fields, "expected_version": turn["version"] if version is None else version},
    )


def texts(turn):
    return [s["text"] for s in turn["say"]]


def card(turn, medicine_id):
    return next(m for m in turn["view"]["medicines"] if m["id"] == medicine_id)


def at_dolo_readback(client):
    """The printed sample with Dolo 650 confirmed-ready: awaiting the read-back of m1."""
    turn = answer(client, start(client), "strength:650")
    assert turn["awaiting"]["kind"] == "confirm"
    return turn


# -- typed edits ----------------------------------------------------------------------------


def test_a_typed_strength_is_read_back_and_undo_restores_the_old_one(rx_client):
    turn = at_dolo_readback(rx_client)
    res = edit(rx_client, turn, "m1", {"strength": "500"})
    assert res.status_code == 200, res.text
    turn = res.json()
    assert texts(turn)[-1] == "Dolo 500, one tablet, in the morning and at night, after food, for 5 days. Is that correct?"
    assert [o["id"] for o in turn["awaiting"]["options"]] == ["correct", "change", "undo"]
    assert [o["label"] for o in turn["awaiting"]["options"]] == ["Correct", "Change", "Undo change"]
    dolo = card(turn, "m1")
    assert dolo["status"] == "pending" and dolo["pending_edit"] is True
    assert dolo["fields"]["strength"]["source"] == "caregiver_text"

    turn = answer(rx_client, turn, "undo")
    assert texts(turn)[-1].startswith("Dolo 650, one tablet")
    assert card(turn, "m1")["fields"]["strength"]["value"] == "650"


def test_a_typed_change_never_counts_until_correct(rx_client, rx_walk):
    turn = at_dolo_readback(rx_client)
    turn = edit(rx_client, turn, "m1", {"strength": "500"}).json()
    assert card(turn, "m1")["status"] == "pending"
    # A bare yes at the read-back is a Correct; anything else leaves the card unconfirmed.
    turn = answer(rx_client, turn, "correct")
    assert card(turn, "m1")["status"] == "confirmed"
    assert card(turn, "m1")["fields"]["strength"]["value"] == "500"


def test_a_strength_outside_a_matched_family_is_refused_with_the_valid_ones(rx_client):
    turn = at_dolo_readback(rx_client)
    res = edit(rx_client, turn, "m1", {"strength": "300"})
    assert res.status_code == 422
    assert res.json() == {"errors": {"strength": "Strength must be 500 or 650"}}
    after = rx_client.get(f"/api/rx/{turn['prescription_id']}").json()
    assert card(after, "m1")["fields"]["strength"]["value"] == "650"  # nothing changed
    assert after["version"] == turn["version"]


@pytest.mark.parametrize("value", ["0", "400", "-3", "abc", ""])
def test_a_duration_outside_one_to_365_is_refused(rx_client, value):
    turn = at_dolo_readback(rx_client)
    res = edit(rx_client, turn, "m1", {"duration": value})
    assert res.status_code == 422
    assert "duration" in res.json()["errors"]


def test_ongoing_and_a_number_are_accepted_as_a_duration(rx_client):
    turn = at_dolo_readback(rx_client)
    turn = edit(rx_client, turn, "m1", {"duration": "ongoing"}).json()
    assert texts(turn)[-1].endswith("with no end date. Is that correct?")
    turn = edit(rx_client, turn, "m1", {"duration": "10"}).json()
    assert texts(turn)[-1].endswith("for 10 days. Is that correct?")


def test_a_blank_pattern_is_refused_and_weekly_leads_to_the_unsupported_turn(rx_client):
    turn = at_dolo_readback(rx_client)
    res = edit(rx_client, turn, "m1", {"pattern": "  "})
    assert res.status_code == 422 and "pattern" in res.json()["errors"]

    res = edit(rx_client, turn, "m1", {"pattern": "weekly"})
    assert res.status_code == 200, res.text
    turn = res.json()
    assert turn["awaiting"]["reason"] == "unsupported"
    assert texts(turn)[-2] == "Dolo 650: I can't schedule this — please ask your doctor or pharmacist."
    ids = [o["id"] for o in turn["awaiting"]["options"]]
    assert ids[:2] == ["keep", "remove"] and not any(i.startswith("pattern:") for i in ids)
    assert "undo" in ids  # a mistyped "weekly" can be taken back


def test_a_form_other_than_tablet_or_capsule_is_not_scheduled(rx_client):
    turn = at_dolo_readback(rx_client)
    turn = edit(rx_client, turn, "m1", {"form": "cream"}).json()
    assert turn["awaiting"]["reason"] == "unsupported"
    assert card(turn, "m1")["unsupported_reason"] == "form"
    turn = answer(rx_client, turn, "undo")
    assert card(turn, "m1")["unsupported_reason"] is None


def test_invalid_fields_report_every_problem_and_change_nothing(rx_client):
    turn = at_dolo_readback(rx_client)
    res = edit(rx_client, turn, "m1", {"strength": "300", "dose_count": "7", "food": "sometimes", "colour": "red", "brand": "x" * 81})
    assert res.status_code == 422
    assert set(res.json()["errors"]) == {"strength", "dose_count", "food", "colour", "brand"}
    assert edit(rx_client, turn, "m1", {}).status_code == 422


def test_a_typed_brand_runs_the_normal_doubt_rules(rx_client):
    turn = at_dolo_readback(rx_client)
    # "Telma 40" is exact but sounds like Telma H: Nadi asks which one, then reads it back.
    turn = edit(rx_client, turn, "m1", {"brand": "Telma 40", "strength": "40"}).json()
    assert turn["awaiting"]["kind"] == "field" and turn["awaiting"]["field"] == "brand"
    assert "brand:telma" in [o["id"] for o in turn["awaiting"]["options"]]
    assert "brand:telma h" in [o["id"] for o in turn["awaiting"]["options"]]
    turn = answer(rx_client, turn, "brand:telma")
    assert turn["awaiting"]["kind"] == "confirm"
    assert texts(turn)[-1].startswith("Telma 40, ")
    assert texts(turn)[-1].endswith("Is that correct?")

    # A name that is not on Nadi's list is kept as written or removed, never guessed.
    turn = edit(rx_client, turn, "m1", {"brand": "Zzyqx Forte"}).json()
    assert turn["awaiting"]["kind"] == "brand_free"
    assert texts(turn)[0] == "I can't find that name."


# -- add a missed medicine ---------------------------------------------------------------------


def test_add_a_medicine_labels_it_and_waits_for_the_form(rx_client, rx_walk):
    turn = rx_walk(rx_client, start(rx_client))
    res = rx_client.post(f"/api/rx/{turn['prescription_id']}/medicines", json={"expected_version": turn["version"]})
    assert res.status_code == 200, res.text
    added = res.json()
    assert added["awaiting"]["kind"] == "edit" and added["awaiting"]["medicine_id"] == "m4"
    assert texts(added) == ["Please fill in the new medicine."]
    new = card(added, "m4")
    assert new["source"] == "caregiver" and new["added_label"] == "Added by caregiver"
    assert new["status"] == "pending" and new["title"] == "New medicine"
    assert all(f["value"] in (None, "") for f in new["fields"].values())
    assert added["view"]["cursor"] == "m4"

    # Brand and timing are required; the rest is asked by the normal doubt policy.
    res = edit(rx_client, added, "m4", {"duration": "30"})
    assert res.status_code == 422 and set(res.json()["errors"]) == {"brand", "pattern"}

    turn = edit(rx_client, added, "m4", {"brand": "Telma 40", "pattern": "OD", "duration": "30"}).json()
    assert turn["awaiting"]["kind"] == "field" and turn["awaiting"]["field"] == "brand"  # Telma 40 / Telma H question
    turn = answer(rx_client, turn, "brand:telma")
    # The remaining questions (dose, food) are answered like any other, then the read-back.
    for _ in range(6):
        if turn["awaiting"]["kind"] == "confirm":
            break
        turn = answer(rx_client, turn, turn["awaiting"]["options"][0]["id"])
    assert turn["awaiting"]["kind"] == "confirm"
    turn = answer(rx_client, turn, "correct")
    assert turn["status"] == "summary"
    summary = {m["name"]: m for m in turn["view"]["summary"]["medicines"]}
    assert summary["Telma 40"]["provenance_label"] == "Added by caregiver"
    assert summary["Dolo 650"]["provenance_label"] == "Hand-written fixture (not recorded output)"


def test_an_added_card_can_be_removed_and_a_card_removed_is_not_saved(rx_client, rx_walk):
    turn = rx_walk(rx_client, start(rx_client))
    rx_id = turn["prescription_id"]
    removed = rx_client.request("DELETE", f"/api/rx/{rx_id}/medicines/m2", json={"expected_version": turn["version"]})
    assert removed.status_code == 200, removed.text
    turn = removed.json()
    assert texts(turn)[0] == "Removed."
    assert card(turn, "m2")["status"] == "removed"
    assert [m["name"] for m in turn["view"]["summary"]["medicines"]] == ["Dolo 650", "Combiflam"]
    assert turn["awaiting"]["kind"] == "summary"

    done = rx_client.post(f"/api/rx/{rx_id}/confirm", json={"expected_version": turn["version"]})
    assert done.status_code == 200, done.text
    conn = connect(rx_client.app.state.settings.db_path)
    try:
        assert [r["brand"] for r in conn.execute("SELECT brand FROM medicines ORDER BY position")] == ["Dolo 650", "Combiflam"]
    finally:
        conn.close()


def test_deleting_the_current_card_moves_on_to_the_next_pending_medicine(rx_client):
    turn = start(rx_client)
    assert turn["awaiting"]["medicine_id"] == "m1"
    res = rx_client.request("DELETE", f"/api/rx/{turn['prescription_id']}/medicines/m1", json={"expected_version": turn["version"]})
    assert res.status_code == 200, res.text
    turn = res.json()
    assert card(turn, "m1")["status"] == "removed"
    assert turn["awaiting"]["medicine_id"] == "m2"
    assert texts(turn)[0] == "Removed."


def test_deleting_another_card_keeps_the_current_question(rx_client):
    turn = start(rx_client)
    res = rx_client.request("DELETE", f"/api/rx/{turn['prescription_id']}/medicines/m3", json={"expected_version": turn["version"]})
    turn = res.json()
    assert turn["awaiting"]["medicine_id"] == "m1" and turn["awaiting"]["field"] == "strength"
    again = rx_client.request("DELETE", f"/api/rx/{turn['prescription_id']}/medicines/m3", json={"expected_version": turn["version"]})
    assert again.status_code == 422  # already removed


# -- versions and ids -----------------------------------------------------------------------------


def test_every_route_checks_the_version_and_the_ids(rx_client):
    turn = at_dolo_readback(rx_client)
    rx_id = turn["prescription_id"]
    stale = turn["version"] - 1
    assert edit(rx_client, turn, "m1", {"strength": "500"}, version=stale).status_code == 409
    assert rx_client.post(f"/api/rx/{rx_id}/medicines", json={"expected_version": stale}).status_code == 409
    assert rx_client.request("DELETE", f"/api/rx/{rx_id}/medicines/m1", json={"expected_version": stale}).status_code == 409

    ok = {"expected_version": turn["version"]}
    for bad in ("m1; DROP", "x1", "M1", "m1234", "m"):
        assert rx_client.post(f"/api/rx/{rx_id}/medicines/{bad}/edit", json={"fields": {"strength": "500"}, **ok}).status_code == 404
        assert rx_client.request("DELETE", f"/api/rx/{rx_id}/medicines/{bad}", json=ok).status_code == 404
    assert edit(rx_client, turn, "m9", {"strength": "500"}).status_code == 404
    assert rx_client.request("DELETE", f"/api/rx/{rx_id}/medicines/m9", json=ok).status_code == 404
    assert rx_client.post("/api/rx/not-an-id/medicines", json=ok).status_code == 404
    assert edit(rx_client, {"prescription_id": "0" * 32, "version": 0}, "m1", {"strength": "500"}).status_code == 404


def test_an_extra_key_in_the_body_is_refused(rx_client):
    turn = at_dolo_readback(rx_client)
    res = rx_client.post(
        f"/api/rx/{turn['prescription_id']}/medicines/m1/edit",
        json={"fields": {"strength": "500"}, "expected_version": turn["version"], "admin": True},
    )
    assert res.status_code == 422



# -- the validator on its own ----------------------------------------------------------------------


def _validate(fields, brand="Zzyqx Forte", origin="extracted"):
    from datetime import datetime
    from pathlib import Path

    from app.calls.slots import DEFAULT_MEAL_TIMES
    from app.clock import IST
    from app.refdata.loader import get_reference_data
    from app.rx.machine import Ctx, validate_edit
    from app.rx.matcher import BrandMatcher
    from app.rx.model import FieldState, Medicine
    from app.samples import FIELDS

    ref = get_reference_data(Path("data"))
    ctx = Ctx(ref=ref, matcher=BrandMatcher(ref), now=datetime(2026, 11, 28, 15, 0, tzinfo=IST), meals=dict(DEFAULT_MEAL_TIMES))
    values = {name: FieldState() for name in FIELDS}
    values["brand"] = FieldState(value=brand)
    return validate_edit(fields, Medicine(id="m1", position=1, origin=origin, fields=values), ctx)


def test_an_unmatched_medicine_takes_a_number_as_its_strength():
    assert _validate({"strength": "500 mg"}) == ({"strength": "500 mg"}, {})
    values, errors = _validate({"strength": "lots"})
    assert values == {} and errors == {"strength": "Type a number, for example 500"}


def test_typed_words_are_normalised_like_tap_choices():
    values, errors = _validate({"form": "Tablets", "food": "ac", "dose_count": "one and a half", "pattern": "b.d.", "duration": "2 weeks"})
    assert errors == {}
    assert values == {"form": "tablet", "food": "AC", "dose_count": 1.5, "pattern": "BD", "duration_days": 14}
    assert _validate({"food": "none"})[0] == {"food": None}
    assert _validate({"duration": "Ongoing"})[0] == {"duration_days": "ongoing"}


def test_a_name_longer_than_80_characters_or_a_blank_one_is_refused():
    assert "brand" in _validate({"brand": "x" * 81})[1]
    assert "brand" in _validate({"brand": "   "})[1]
    assert _validate({"brand": "Telma 40"}) == ({"brand": "Telma 40"}, {})


def test_a_medicine_the_caregiver_added_needs_a_brand_and_a_pattern():
    assert _validate({"duration": "5"}, brand="", origin="caregiver")[1] == {
        "brand": "Type the medicine name",
        "pattern": "Type the timing, for example 1-0-1 or OD",
    }


# -- WR-01: a medicine Nadi will not schedule cannot be edited into a scheduled one ------------------------


def test_a_weekly_medicine_cannot_be_edited_into_a_daily_one(rx_client):
    turn = at_dolo_readback(rx_client)
    turn = edit(rx_client, turn, "m1", {"pattern": "weekly"}).json()
    assert card(turn, "m1")["unsupported_reason"] == "weekly" and card(turn, "m1")["locked"] is True
    for fields in ({"pattern": "OD"}, {"form": "tablet"}, {"pattern": "1-0-1", "form": "tablet"}, {"brand": "Dolo 650"}):
        res = edit(rx_client, turn, "m1", fields)
        assert res.status_code == 422, (fields, res.text)
        assert "will not schedule" in res.json()["detail"]
    after = rx_client.get(f"/api/rx/{turn['prescription_id']}").json()
    assert card(after, "m1")["unsupported_reason"] == "weekly"
    assert after["version"] == turn["version"]  # nothing changed, nothing saved
    # The only ways out are Keep without reminders, Remove, or Undo of the typed "weekly".
    turn = answer(rx_client, turn, "undo")
    assert card(turn, "m1")["unsupported_reason"] is None and card(turn, "m1")["locked"] is False


def test_a_syrup_cannot_be_edited_to_a_tablet_and_scheduled(rx_client):
    turn = at_dolo_readback(rx_client)
    turn = edit(rx_client, turn, "m1", {"form": "syrup"}).json()
    assert card(turn, "m1")["unsupported_reason"] == "syrup"
    assert edit(rx_client, turn, "m1", {"form": "tablet"}).status_code == 422
