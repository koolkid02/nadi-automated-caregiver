# Nadi: the 4-minute demo

One line to open: **"The prescription that talks: it calls you when it is time, and answers when you ask, in your language."**
Say once: the phone is simulated, and Nadi only speaks reviewed lines, so it cannot give medical advice. It never diagnoses.

## Do this BEFORE you go on (not part of the 4 minutes)

1. Instance on 8014 running (`docker ps` shows `nadilive` healthy). Do not rebuild before the demo.
2. Do the whole **setup beforehand**: patient, language English, upload `data/eval/rx_corpus/pdf_text_01.pdf`, review, **Save the schedule**, do the **welcome call** once (tap OK). Then the demo starts from a ready patient.
3. Four tabs, all hard-refreshed: `/phone`, `/caregiver-phone`, `/` (Alerts), and `/debug/trace` on your second screen only.
4. On `/phone`: press **Reset clock to real time**, click once to enable sound, allow the mic. Headphones on.
5. Sarvam balance is fine. Backup: a screen recording of one clean run.

## The 4 minutes

| Time | Beat | What you do | What the room sees |
|---|---|---|---|
| 0:00 to 0:30 | Pitch | Say the line above, then the honesty sentence | Alerts tab (`/`) with the Medicines and Activity tabs |
| 0:30 to 1:00 | The prescription | On `/setup` Step 3 show the read-back of the medicines Nadi read from the PDF (already saved), say "photo or PDF, the caregiver taps to confirm, nothing is guessed" | Tap-first review card |
| 1:00 to 2:15 | Nadi calls her | On `/phone` press **Next call**, then **Accept**. Say: **"I'm feeling good, I took my medicines, and I need to order more."** | Nadi confirms the dose, acknowledges the feeling, and says it asked the family to order. Flip to `/` Medicines: a refill request with her words |
| 2:15 to 3:00 | A symptom | Press **Next call** again, **Accept**, say: **"I took them but my head is aching."** When Nadi asks about the doctor or hospital, say **"No, just let my son know."** | Nadi says it is letting the caregiver know. Flip to `/` Alerts: a health alert with her words |
| 3:00 to 3:40 | Emergency | Put `/caregiver-phone` beside `/phone`. On the patient side say **"I have chest pain."** Accept on the caregiver phone | Caregiver phone rings full screen with her words, both screens say Connected (simulated) |
| 3:40 to 4:00 | Close | Say the roadmap line below | |

**Roadmap line:** "Next, the model rephrases the friendly lines inside a validator, and safety lines stay fixed."

## If something goes wrong (one line each)

- **Nadi doesn't hear you:** press the tap answer button shown, and say it is the no-mic fallback.
- **A call doesn't ring:** press **Ring now**.
- **Anything else:** switch to the screen recording and keep talking.

## What to leave out of the 4 minutes

The welcome call, Call Nadi, the joke redirect, memory follow-up, Hindi, setup from scratch. They all exist and work. Mention them in one sentence if someone asks: "It also takes inbound calls, stays in scope, remembers recent symptoms, and speaks Hindi."

## Claims to avoid

"LLM-powered conversation" or "free-form replies". Real telephony. Tamil or LangGraph. "We never store speech": audio is not stored, short quotes are kept for the caregiver.
