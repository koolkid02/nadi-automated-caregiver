"""Confident replies on a dose call (fix(quick-confident)): a positive signal and no HARD VETO is taken (eaten).

The live feedback: "Did you take the medicine?" "yeah, I feel much better, I did" was still asked again. Real people add filler,
so Nadi must make the call. Taken (eaten) is at least one positive signal and no hard veto word (not, nahi, na, haven't,
didn't, don't, never, yet, later, will, going to, about to, soon, forgot, bhool, skip, nope, नहीं, अभी नहीं, बाद में, भूल).
"but", "lekin", "after", "abhi", "baad" alone, "maybe", "wait", "only" and "except" are filler. A hedge alone ("ok", "theek hai",
"hmm", "maybe", "I think so") holds no positive signal and stays unclear; a bare "ok" at the meal question is still eaten.
The reader is pure, so these are table tests; each bucket holds English, Hindi (Devanagari) and Hinglish sentences.
"""

import pytest

from app.calls.dose import dose_meaning, find_warning, meal_meaning
from app.refdata.loader import get_reference_data

REF = get_reference_data("data")

TAKEN = [
    # English
    "yeah, I feel much better, I did",  # the reported sentence
    "Yes yes, I took them after dinner, thank you for calling",
    "Oh yes, I had my tablets, and the doctor said I should rest",
    "yeah, I took my medicines but the cough is still there",
    "Yep, did it, my knee feels lighter today",
    "I took them with some warm water, maybe a bit late, but I took them",
    "yes, I have taken them only now, after breakfast, and I feel good",
    "Yeah I did, my grandson reminded me, he is a good boy",
    "yes I had them already, you worry too much",
    "yeah yeah, taken, I'm feeling stronger, tell my son I'm fine",
    "I took them just after lunch, the pills are fine, no problem",
    "yes please, I did, thank you beta",
    "Of course I took my medicines, I always take them on time",
    "yup, took them, the water was a bit cold though, anyway I feel fine",
    "I did, I did, the blue tablet and the white one also, wait, both I took",
    "Yeah, taken, taken. Now please let me watch my serial",
    # Hinglish
    "haan haan, maine dawai le li, tabiyat bhi theek lag rahi hai",
    "abhi le li, bas ek minute pehle, ab theek hai",
    "haan beta, dawai kha li, lekin thoda chakkar jaisa lag raha tha",
    "maine tablet le li thi, khane ke baad, sab theek hai",
    "dawai le li, bas thoda sir dard hai, par baaki sab theek",
    "hanji hanji, le liya, aap fikar mat karo, sab thik hai",
    "haan maine dawai le li, doctor sahab ne bola tha, isliye time pe li",
    "yes yes dawai le li, lekin wait, pani bhi pee liya",
    "haan le li, abhi abhi, ab mujhe neend aa rahi hai",
    # Hindi
    "हाँ मैंने दवाई ले ली, अब थोड़ा ठीक लग रहा है",
    "जी हाँ, दवा खा ली, लेकिन सिर थोड़ा भारी है",
    "हां बेटा, मैंने गोली ले ली थी, खाने के बाद",
    "अभी ले ली, बस दो मिनट पहले, अब चाय पी रहा हूं",
    "हाँ हाँ ले लिया, आप चिंता मत कीजिए, सब ठीक है",
    "दवाई ले ली है, शायद थोड़ी देर हो गई, पर ले ली",
    "हाँ जी, मैंने सारी गोलियां खा लीं और पानी भी पी लिया",
    "हां ले ली, डॉक्टर साहब को बता देना कि मैं ठीक हूं",
]
NOT_YET = [
    # English
    "No no, I will take them after dinner, the nurse is coming",
    "I haven't taken them yet, I was just about to, give me a minute",
    "Hold on, I'm going to take them right now",
    "Sorry beta, I forgot, my eyes were tired and I fell asleep",
    "yeah I know I should, but not now, later maybe",
    "I'll have them after my serial, it is almost over",
    "I didn't take them, the tablets are finished and my son is bringing more",
    "No, not yet, I'm still eating my food, so slowly, you know",
    "never mind, I want to skip this one, I feel fine today",
    "I took the morning one but I did not take the evening one",
    "Not right now, my hands are full, I will do it soon, don't worry",
    "Wait wait, I haven't even opened the box yet",
    "no thanks, I don't want them today, my stomach is upset",
    "yes I know, later I will take them, after the news",
    "I was going to, but I forgot where I kept them",
    "Soon, soon, let me finish this tea first",
    "after dinner I'll take them",  # "after" is filler, "will" is the veto
    # Hinglish
    "abhi nahi beta, khana kha ke lunga, thodi der mein",
    "arre bhool gaya, abhi leta hoon, ek minute ruko",
    "haan haan, baad mein le lunga, abhi serial chal raha hai",
    "nahi li abhi tak, pani laa raha hoon",
    "ruko ruko, abhi nahi, main khana kha raha hoon",
    "mujhe dawai nahin leni, theek hoon main",
    "kal le lunga, aaj sir dard hai, bhool jaata hoon",
    # Hindi
    "अभी नहीं बेटा, खाना खा के लूंगा, थोड़ा रुको",
    "मैं दवाई भूल गया, अभी लेता हूँ",
    "बाद में ले लूंगी, अभी टीवी देख रही हूं",
    "नहीं ली, दवाई खत्म हो गई है, बेटा ला रहा है",
    "हां हां, शाम को लूंगा, अभी मत बोलो",
    "आज नहीं लेनी, पेट खराब है",
]
UNCLEAR = [
    # English
    "ok", "okay okay, thank you for calling", "hmm, let me think", "I'm feeling much better today, the pain is almost gone",
    "what time is it now", "maybe", "I think so", "wait a minute, let me find my glasses",
    "the weather is very hot today, I slept badly", "my son is coming tomorrow with the fruits",
    "I am not sure, my memory is weak these days", "I don't remember, did I take them or was it yesterday",
    "did I take my medicines already, tell me", "have I taken them, you tell me", "should I take them with milk or water",
    "sure, go ahead, please do", "thank you beta, God bless you", "hello hello, the line is breaking",
    # Hinglish
    "theek hai theek hai, bolo kya hua", "ji ji, sab theek hai aapka shukriya", "pata nahi, yaad nahi aa raha",
    "kya maine le li, mujhe yaad hi nahi", "ruko ruko, chashma dhundh raha hoon", "aaj mausam bahut garam hai, pankha chalao",
    "hmm achha achha, phir bolo",
    # Hindi
    "ठीक है ठीक है, बताइए क्या बात है", "पता नहीं, मुझे याद नहीं आ रहा", "आज बहुत गर्मी है, पंखा चला दो",
    "क्या मैंने ले ली, आप बताइए", "शायद", "रुको, चश्मा ढूंढ रहा हूं", "धन्यवाद बेटा, भगवान आपका भला करे",
]

EATEN = [
    # English
    "yeah I had my dinner, it was rice and dal, quite tasty",
    "yes, I ate just now, my daughter made khichdi",
    "I already had lunch with the family, thank you for asking",
    "ok",
    "Oh yes, I finished my breakfast, but I am still hungry, maybe a fruit",
    "yeah I did, I even had a banana after that",
    "I have eaten, after the walk, around eight",
    "theek hai",
    "I took my food early today, around seven, because of the rain",
    "I had a little only, the curry was spicy, but I ate",
    "yes of course I ate, you are very caring",
    "I just ate, wait, let me drink water first",
    "Yeah, dinner is done, I am watching the news now",
    "yes yes, lunch finished, my wife served it hot",
    # Hinglish
    "haan maine khana kha liya, aaj dal chawal tha",
    "kha liya beta, lekin thoda kam, pet bhara hua hai",
    "nashta kar liya, abhi abhi, chai bhi pee li",
    "ho gaya khana, ab dawai ka time hai",
    "haan ji, khana ho gaya, maybe thoda dahi bhi liya",
    "kha chuka hoon, ab chai pee raha hoon",
    # Hindi
    "हाँ मैंने खाना खा लिया, आज दाल चावल बनाए थे",
    "खा लिया बेटा, लेकिन थोड़ा कम खाया",
    "नाश्ता कर लिया, अभी अभी, चाय भी पी ली",
    "हाँ जी, खाना हो गया, अब आराम कर रहा हूं",
    "मैंने खा लिया है, आप चिंता मत कीजिए",
    "खा चुकी हूं, बहू ने गरम रोटी दी थी",
]
NOT_EATEN = [
    # English
    "No, not yet, I am waiting for my son to come home",
    "I haven't had my dinner, the power is out and the stove is cold",
    "I will eat after the news, it is only half past seven",
    "Not hungry, I will have something later, don't worry",
    "I forgot to eat, I was talking to my sister on the phone",
    "I want to skip lunch today, my stomach feels heavy",
    "no no, I am going to eat soon, the rice is still cooking",
    "yet to eat, wait a little, I am just about to sit",
    "I didn't eat anything since morning, the maid did not come",
    "nope, I haven't, later",
    "Not now, I'm busy with the grandchildren, they are shouting",
    "I never eat breakfast so early, maybe at ten",
    # Hinglish
    "abhi nahi khaya beta, bahu khana bana rahi hai",
    "nahi, khana baad mein khaunga, abhi bhookh nahi hai",
    "arre khana bhool gaya, TV dekh raha tha",
    "abhi nahi, thodi der mein khaungi, pehle dawai ka dabba dhundhna hai",
    "nahin kiya nashta, aaj vrat hai",
    # Hindi
    "अभी नहीं खाया, बहू खाना बना रही है",
    "खाना बाद में खाऊंगा, अभी नहीं",
    "मैं खाना भूल गया, टीवी देख रहा था",
    "नहीं, आज व्रत है, कुछ नहीं खाया",
]
UNCLEAR_MEAL = [
    # English
    "hmm, let me think about it", "what did you ask, the line is bad", "the weather is nice today, my knees are fine",
    "okay wait, let me look", "maybe", "I think so", "I am not sure, I think I ate, maybe not", "did I eat lunch, you tell me",
    "have I eaten, my memory is weak", "thank you beta, God bless you", "sorry, can you say that slowly", "hello, who is speaking",
    # Hinglish
    "achha achha, phir bolo, aawaz kam aa rahi hai", "pata nahi, yaad nahi aa raha", "ruko ruko, chashma lagata hoon",
    "kya maine khaya, mujhe yaad nahi", "shukriya beta, bhagwan bhala kare",
    # Hindi
    "क्या मैंने खाया, आप बताइए", "पता नहीं, याद नहीं आ रहा", "रुको, चश्मा ढूंढ रहा हूं",
    "आज मौसम बहुत अच्छा है, बाहर बारिश हो रही है",
]


@pytest.mark.parametrize("text", TAKEN)
def test_confident_replies_are_taken(text):
    assert dose_meaning(text, REF) == "taken"


@pytest.mark.parametrize("text", NOT_YET)
def test_a_hard_veto_is_never_taken(text):
    assert dose_meaning(text, REF) == "not_yet"


@pytest.mark.parametrize("text", UNCLEAR)
def test_no_positive_signal_or_a_doubt_is_unclear(text):
    assert dose_meaning(text, REF) == "unclear"


@pytest.mark.parametrize("text", EATEN)
def test_confident_replies_are_eaten(text):
    assert meal_meaning(text, REF) == "eaten"


@pytest.mark.parametrize("text", NOT_EATEN)
def test_a_hard_veto_is_never_eaten(text):
    assert meal_meaning(text, REF) == "not_eaten"


@pytest.mark.parametrize("text", UNCLEAR_MEAL)
def test_no_positive_signal_or_a_doubt_is_unclear_at_the_meal(text):
    assert meal_meaning(text, REF) == "unclear"


def test_every_bucket_holds_at_least_fifteen_sentences_in_three_languages():
    for table in (TAKEN, NOT_YET, UNCLEAR, EATEN, NOT_EATEN, UNCLEAR_MEAL):
        assert len(table) >= 15
        devanagari = [t for t in table if any("\u0900" <= ch <= "\u097f" for ch in t)]
        hinglish = [t for t in table if t not in devanagari and any(w in t.lower() for w in ("haan", "nahi", "nahin", "beta", "le li", "kha", "dawai", "ruko", "pata", "achha", "shukriya"))]
        english = [t for t in table if t not in devanagari and t not in hinglish]
        assert len(devanagari) >= 3 and len(hinglish) >= 3 and len(english) >= 3, table[:2]


def test_the_reported_sentence_and_the_examples_of_the_brief():
    assert dose_meaning("yeah, I feel much better, I did", REF) == "taken"
    assert dose_meaning("I took them after dinner", REF) == "taken"  # "after" is just a time word
    assert dose_meaning("abhi le li", REF) == "taken"  # "abhi" is just-now
    assert dose_meaning("after dinner I'll take them", REF) == "not_yet"  # "will" is a veto
    assert meal_meaning("ok", REF) == "eaten"  # a bare ok at the meal question is still eaten


@pytest.mark.parametrize("word", ["but", "lekin", "after", "abhi", "baad", "maybe", "wait", "only", "except"])
def test_the_removed_vetoes_no_longer_block_a_taken_reply(word):
    assert dose_meaning(f"yes I took them {word} I feel fine", REF) == "taken"
    assert meal_meaning(f"yes I ate {word} I feel fine", REF) == "eaten"


@pytest.mark.parametrize(
    "word",
    ["not", "nahi", "nahin", "na", "haven't", "hasn't", "didn't", "don't", "never", "yet", "later", "will", "soon", "forgot",
     "bhool", "skip", "nope", "नहीं", "भूल"],
)
def test_every_hard_veto_blocks_a_taken_reply(word):
    assert dose_meaning(f"yes I took them {word}", REF) == "not_yet"
    assert meal_meaning(f"yes I ate {word}", REF) == "not_eaten"


@pytest.mark.parametrize("phrase", ["going to", "about to", "अभी नहीं", "बाद में", "baad mein"])
def test_the_veto_phrases_block_a_taken_reply(phrase):
    assert dose_meaning(f"yes I took them {phrase}", REF) == "not_yet"


@pytest.mark.parametrize("text", ["ok", "okay", "theek hai", "hmm", "maybe", "I think so", "ji", "ठीक है", "wait", "but"])
def test_a_hedge_alone_is_unclear_at_the_medicine_question(text):
    assert dose_meaning(text, REF) == "unclear"


@pytest.mark.parametrize("text", ["", "   ", "...", "?", "\n"])
def test_silence_and_an_empty_transcript_are_never_taken_or_eaten(text):
    assert dose_meaning(text, REF) == "unclear"
    assert meal_meaning(text, REF) == "unclear"


def test_a_meal_is_not_a_medicine_signal():
    assert dose_meaning("I had my dinner", REF) == "unclear"
    assert dose_meaning("I ate dinner and I had a headache", REF) == "unclear"
    assert dose_meaning("I had my dinner and took them", REF) == "taken"


@pytest.mark.parametrize(
    "text",
    ["I took it but I feel dizzy", "yeah I took them, a little dizziness though", "le li, chakkar aa raha hai", "हाँ ले ली, चक्कर आ रहा है"],
)
def test_a_taken_reply_with_a_warning_word_is_both(text):
    """The route checks the warning first (D-04) and also records the dose: both readings must hold for the same words."""
    assert find_warning(text, REF) is not None
    assert dose_meaning(text, REF) == "taken"
