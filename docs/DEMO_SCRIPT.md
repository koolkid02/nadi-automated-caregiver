# Nadi demo script (about 7 minutes)

One line to open with: **"The prescription that talks: it calls you when it is time, and answers when you ask, in your language."**

Honest framing to say once, early: the phone is **simulated** (no real call is placed); speech recognition and voice are Sarvam; Nadi only speaks reviewed fixed lines and facts from the patient's own prescription, so it cannot improvise medical advice. It never diagnoses.

## Before you go on stage (10 minutes)

1. Sarvam balance is enough (dashboard). Headphones on, so the mic does not hear Nadi.
2. Fresh start: `docker compose down -v` then
   `NADI_SEED_DEMO=0 NADI_DEBUG_TRACE=1 APP_PORT=8014 COMPOSE_PROJECT_NAME=nadilive docker compose up --build -d` (run in the project folder, with your `.env` present).
3. Open four tabs, hard-refresh each:
   - Caregiver app: `localhost:8014/setup` (then `/` for Alerts)
   - Patient phone: `localhost:8014/phone`
   - Caregiver phone: `localhost:8014/caregiver-phone`
   - Trace (your second screen only, shows what Nadi heard): `localhost:8014/debug/trace`
4. On `/phone` press **Reset clock to real time**, click once to enable sound, and allow the microphone.
5. Have the prescription ready: `data/eval/rx_corpus/pdf_text_01.pdf` (a clean test prescription; it reads as Demoformin and Placebex).
6. Backup: a screen recording of one clean run, and demo mode (no key) still works for everything except reading new photos.

## Beat 1 (1 min): caregiver sets up in four taps

Tab `/setup`.
1. **Step 1:** patient name and phone, language English, press **Hear how Nadi sounds** (Nadi speaks the welcome line). Add one allergy and one condition (chips). Set the alert contact (caregiver). Say: "The caregiver does this once; the product is the phone call, not the app."
2. **Step 2:** **Upload** the PDF. "Photo or PDF, no typing." Wait for "Nadi read 2 medicines".
3. **Step 3 (tap-first review):** the card shows what Nadi read and what was printed. Tap **Check this** on anything amber, choose the time, then **Save the schedule**. Say: "Nadi only reads; the caregiver decides. Nothing is guessed silently."
4. **Step 4:** **Start welcome call**.

## Beat 2 (1.5 min): the welcome call, hands-free

Tab `/phone`. The phone rings. Press **Accept**.
- Nadi: "Hi, I am Nadi. I am an automated call, and I am here to take care of you." Tap **OK, call me** (explicit consent).
- Nadi: "How are you feeling right now?" Say **"I'm feeling better today."**
- Nadi reflects it back, then tells you what happens next from the real schedule ("You have 2 medicines. I will call you around ...").
- Say **"No, nothing."** to the family question. Nadi closes with "Take care. I will talk to you soon."
Point out: no buttons needed; the call is voice.

## Beat 3 (2 min): a dose call with a mixed sentence and a symptom

Demo controls on `/phone`: press **Next call** (jumps to the next dose time; the phone rings). **Accept.**
- Nadi: "It is time for your medicines ... Have you taken them?"
- Say: **"I'm feeling good, I took my medicines, and I need to order more."**
- Nadi answers everything in order: dose confirmed, feeling acknowledged, "I have asked your family to order more medicines." Show the **Medicines** tab: a refill-request alert with your own words.
- Press **Next call** again. Say: **"I have taken them but my head is aching and my hands are shivering."**
- Nadi: "I am sorry you feel that way. I am letting your caregiver know right now." then "Should I also contact your doctor or the hospital?" Say **"No, just let my son know."** Nadi: "Okay. Your caregiver knows, and I am here."
- Show the **Alerts** tab at `/`: a health alert with the patient's quote. Say: "The dose was recorded; the caregiver was told; Nadi did not give medical advice."

## Beat 4 (1 min): she calls Nadi, and Nadi stays in scope

On `/phone` press **Call Nadi** (bottom of the lock screen). Stay quiet 3 seconds: Nadi greets and listens. Then:
- Say **"Can you tell me a joke?"** Nadi: "I can't help you with that. I can help you take care of your medicines and how you are feeling."
- Say **"What time is my next tablet?"** Nadi answers from her own schedule.
- Say **"Did you tell my son about my headache?"** Nadi answers from the alert record (memory: it remembers recent alerts for 72 hours).
Say: "Out-of-scope or unclear requests never reach the caregiver. Only health matters do."

## Beat 5 (1 min): emergency redirect

On `/phone` demo controls press **Open caregiver phone** (second tab, side by side), then on the patient side say **"I have chest pain."** (or press **Simulate emergency**).
- Nadi: "I'm alerting <caregiver> right now. Please stay where you are. If it feels serious, please call 108."
- The caregiver phone rings full screen with the patient's words. Press **Accept**: both screens show Connected (simulated). Press **I'm with her**: follow-ups stop.
Say: "If the first contact does not pick up in 60 seconds, it rings the next one, then keeps checking back every five minutes."

## Close (30 s)

- The Alerts tab: urgent first, then health, then refill. Activity tab: meals, water, feelings from the calls. Visit prep: a summary for the doctor, labelled "not a diagnosis".
- Roadmap line: "Next stage is more natural conversation, with a model composing replies behind the same guardrails: safety first, grounded in her own records, checked before speaking, fixed fallback."

## If something goes wrong

| Problem | Do this |
|---|---|
| Nadi does not hear you | Check the level bar and the mic permission; use **Demo replies** (tap buttons) and say it is the no-mic fallback |
| The photo will not read | Use one of the 3 sample prescriptions on Step 2, or switch to the recording |
| A call does not ring | Press **Ring now**; check the clock (**Reset clock to real time**) |
| Wrong reading of a sentence | Open `/debug/trace` to see what Nadi heard; say it again more slowly |
| API credits or network fail | Demo mode still runs the whole flow with recorded voice; say so honestly |

## Claims to avoid

- "AI-generated conversation" or "free-form replies" (the spoken lines are reviewed fixed phrases).
- Real telephony (it is simulated), Tamil or LangGraph (not built), real ordering (the order is an alert to the family).
- "We never store speech": audio is never stored, but short quotes are kept for the caregiver (see `docs/DATA_MAP.md`).
