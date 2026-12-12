"""Profile-safety rules: table-driven over every rule, both languages, and the honesty guards."""

import pytest

from app.profile_rules import Flag, check_meal_text, check_medicines, load_rules

RULES = load_rules()
IDS = [r["id"] for r in RULES]


def med(brand, *generics, matched=None):
    return {"brand": brand, "matched_brand": matched, "generic_ingredients": list(generics)}


def ids(flags):
    return {f.rule_id for f in flags}


MED_CASES = [
    ("allergy_penicillin", {"allergies": ["Penicillin"]}, med("Mox 500", "amoxicillin")),
    ("allergy_penicillin", {"allergies": ["पेनिसिलिन"]}, med("Augmentin 625")),
    ("allergy_penicillin", {"allergies": ["penisilin allergy"]}, med("Novamox")),
    ("allergy_sulfa", {"allergies": ["sulfa allergy"]}, med("Septran DS", "sulfamethoxazole", "trimethoprim")),
    ("allergy_sulfa", {"allergies": ["सल्फा"]}, med("Bactrim")),
    ("allergy_aspirin_nsaid", {"allergies": ["aspirin"]}, med("Ecosprin 75", "aspirin")),
    ("allergy_aspirin_nsaid", {"allergies": ["NSAID allergy"]}, med("Voveran", "diclofenac")),
    ("allergy_aspirin_nsaid", {"allergies": ["dard ki dawa allergy"]}, med("Combiflam")),
    ("cond_kidney_nsaid", {"conditions": ["kidney disease"]}, med("Brufen 400", "ibuprofen")),
    ("cond_kidney_nsaid", {"conditions": ["किडनी की बीमारी"]}, med("Voveran SR", "diclofenac")),
    ("cond_kidney_nsaid", {"conditions": ["gurde ki problem"]}, med("Combiflam")),
    ("cond_ulcer_nsaid", {"conditions": ["stomach ulcer"]}, med("Zerodol", "aceclofenac")),
    ("cond_ulcer_nsaid", {"conditions": ["अल्सर"]}, med("Disprin")),
    ("cond_asthma_betablocker", {"conditions": ["asthma"]}, med("Ciplar 10", "propranolol")),
    ("cond_asthma_betablocker", {"conditions": ["दमा"]}, med("Aten 50", "atenolol")),
    ("cond_asthma_betablocker", {"conditions": ["dama"]}, med("Betaloc")),
    ("cond_bp_decongestant", {"conditions": ["high BP"]}, med("Sinarest", "phenylephrine")),
    ("cond_bp_decongestant", {"conditions": ["ब्लड प्रेशर"]}, med("D Cold Total", "pseudoephedrine")),
    ("cond_bp_nsaid", {"conditions": ["hypertension"]}, med("Brufen", "ibuprofen")),
    ("cond_diabetes_steroid", {"conditions": ["Diabetes"]}, med("Wysolone 10", "prednisolone")),
    ("cond_diabetes_steroid", {"conditions": ["शुगर"]}, med("Omnacortil")),
    ("cond_diabetes_steroid", {"conditions": ["sugar patient"]}, med("Dexona", "dexamethasone")),
]


@pytest.mark.parametrize("rule_id,profile,medicine", MED_CASES)
def test_medicine_rules_fire(rule_id, profile, medicine):
    flags = check_medicines(profile, [medicine], RULES)
    assert rule_id in ids(flags)
    flag = next(f for f in flags if f.rule_id == rule_id)
    assert isinstance(flag, Flag) and flag.subject and flag.source


MEAL_CASES = [
    ("food_diabetes_sugar", {"conditions": ["diabetes"]}, "Had two gulab jamun after lunch"),
    ("food_diabetes_sugar", {"conditions": ["शुगर"]}, "आज मिठाई खाई"),
    ("food_diabetes_sugar", {"conditions": ["sugar"]}, "kal raat mithai khayi aur cold drink"),
    ("food_diabetes_sugar", {"diet": ["diabetic"]}, "chai with extra sugar"),
    ("food_bp_salt", {"conditions": ["high BP"]}, "ate papad and pickle"),
    ("food_bp_salt", {"conditions": ["बीपी"]}, "आज अचार खाया"),
    ("food_bp_salt", {"diet": ["low salt"]}, "achar aur namkeen"),
    ("food_allergy_peanut", {"allergies": ["peanut"]}, "peanut chutney with idli"),
    ("food_allergy_peanut", {"allergies": ["मूंगफली"]}, "मूंगफली की चिक्की"),
    ("food_allergy_peanut", {"allergies": ["moongfali"]}, "moongfali khayi"),
    ("food_allergy_milk", {"allergies": ["milk allergy"]}, "had curd rice"),
    ("food_allergy_milk", {"allergies": ["दूध"]}, "एक गिलास दूध पिया"),
    ("food_allergy_milk", {"allergies": ["doodh"]}, "paneer sabzi"),
    ("food_allergy_egg", {"allergies": ["egg"]}, "boiled eggs for breakfast"),
    ("food_allergy_egg", {"allergies": ["अंडा"]}, "नाश्ते में अंडे"),
    ("food_allergy_egg", {"allergies": ["anda"]}, "anda bhurji"),
    ("food_allergy_shellfish", {"allergies": ["shellfish"]}, "prawn curry"),
    ("food_allergy_shellfish", {"allergies": ["झींगा"]}, "झींगे की सब्ज़ी"),
    ("food_allergy_shellfish", {"allergies": ["jhinga"]}, "jhinga masala"),
]


@pytest.mark.parametrize("rule_id,profile,text", MEAL_CASES)
def test_meal_rules_fire(rule_id, profile, text):
    assert rule_id in ids(check_meal_text(profile, text, RULES))


def test_every_rule_is_covered_by_a_case():
    covered = {c[0] for c in MED_CASES} | {c[0] for c in MEAL_CASES}
    assert covered == set(IDS)


def test_rule_count_and_meta():
    import json

    from app.profile_rules import RULES_PATH

    meta = json.loads(RULES_PATH.read_text(encoding="utf-8"))["_meta"]
    assert "not medical advice" in meta["description"].lower() and "clinician" in meta["description"].lower()
    assert 10 <= len(RULES) <= 15


def test_empty_profile_flags_nothing():
    assert check_medicines({}, [med("Brufen", "ibuprofen")], RULES) == []
    assert check_medicines({"allergies": [], "conditions": [], "diet": []}, [med("Brufen")], RULES) == []
    assert check_meal_text({}, "mithai achar peanut egg", RULES) == []
    assert check_medicines(None, None, RULES) == [] and check_meal_text(None, None, RULES) == []


def test_unknown_terms_match_nothing_and_never_error():
    profile = {"allergies": ["zzz", "", None, 5], "conditions": ["unknownitis", "😀"], "diet": ["xyz"]}
    assert check_medicines(profile, [med("Brufen", "ibuprofen"), {}, None, "x"], RULES) == []
    assert check_meal_text(profile, "mithai achar", RULES) == []


def test_medicine_with_no_match():
    assert check_medicines({"allergies": ["penicillin"], "conditions": ["kidney disease"]}, [med("Dolo 650", "paracetamol")], RULES) == []


def test_brand_vs_generic_both_work():
    profile = {"allergies": ["penicillin"]}
    assert "allergy_penicillin" in ids(check_medicines(profile, [med("Unknownbrand", "Amoxicillin")], RULES))
    assert "allergy_penicillin" in ids(check_medicines(profile, [med("Augmentin")], RULES))
    assert "allergy_penicillin" in ids(check_medicines(profile, [med("Typo", matched="Augmentin")], RULES))


def test_subject_prefers_matched_brand():
    flags = check_medicines({"allergies": ["aspirin"]}, [med("ecosprin", matched="Ecosprin 75")], RULES)
    assert flags[0].subject == "Ecosprin 75"


def test_no_cross_firing():
    flags = check_medicines({"conditions": ["asthma"]}, [med("Brufen", "ibuprofen")], RULES)
    assert flags == []
    assert check_meal_text({"allergies": ["peanut"]}, "mithai and achar", RULES) == []


def test_word_boundaries():
    assert check_meal_text({"allergies": ["egg"]}, "eggplant curry", RULES) == []
    assert check_meal_text({"conditions": ["diabetes"]}, "sweetcorn", RULES) == []


def test_multiple_flags_and_dedupe():
    profile = {"allergies": ["aspirin"], "conditions": ["kidney disease", "high bp"]}
    flags = check_medicines(profile, [med("Brufen", "ibuprofen"), med("Brufen", "ibuprofen")], RULES)
    assert ids(flags) == {"allergy_aspirin_nsaid", "cond_kidney_nsaid", "cond_bp_nsaid"}
    assert len(flags) == 3


def test_accepts_rules_dict_wrapper():
    import json

    from app.profile_rules import RULES_PATH

    wrapped = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    assert check_meal_text({"allergies": ["egg"]}, "egg", wrapped)


@pytest.mark.parametrize("rule", RULES, ids=IDS)
def test_rule_shape(rule):
    assert rule["source"].strip()
    assert rule["kind"] in ("drug_allergy", "condition_drug", "condition_food")
    assert rule["severity"] in ("warning", "info")
    for field in ("trigger", "match"):
        for lang in ("en", "hi", "hinglish"):
            assert rule[field][lang], (rule["id"], field, lang)
    assert any("ऀ" <= c <= "ॿ" for c in rule["message_hi"])
    assert rule["message_en"].strip() and rule["message_hi"].strip()


@pytest.mark.parametrize("rule", RULES, ids=IDS)
def test_messages_never_diagnose_and_defer_to_a_professional(rule):
    for msg in (rule["message_en"], rule["message_hi"]):
        low = msg.lower()
        assert "diagnos" not in low and "you have" not in low and "safe" not in low
    assert "doctor or pharmacist" in rule["message_en"]
    assert "डॉक्टर या फार्मासिस्ट" in rule["message_hi"]
