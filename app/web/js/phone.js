// The patient's simulated phone. Phase 1 shows the idle call card; plans 01-04
// and 01-07 extend it with ringing, answering and replies.
// DOM is built with createElement/textContent only.

const LANGUAGE_NAMES = { en: "English", hi: "Hindi" };

export function mountPhone(el, { fullScreen = false } = {}) {
  el.textContent = "";

  const card = document.createElement("div");
  card.className = "call-card";
  card.id = "call-card";

  const title = document.createElement("h2");
  title.textContent = "Patient's phone";
  const status = document.createElement("p");
  status.className = "call-card__status";
  status.textContent = "No call right now";
  const detail = document.createElement("p");
  detail.className = "muted";
  detail.id = "call-detail";

  card.append(title, status, detail);
  el.append(card);

  if (fullScreen) {
    const hint = document.createElement("p");
    hint.className = "hint";
    hint.textContent = "This is the patient's phone. Calls ring here.";
    el.append(hint);
  }

  fetch("/api/patient")
    .then((r) => r.json())
    .then((data) => {
      const p = data.patient;
      detail.textContent = p
        ? "Calls go to " + p.name + " in " + (LANGUAGE_NAMES[p.language] || p.language)
        : "Save a patient profile to receive calls";
    })
    .catch((err) => {
      detail.textContent = "Save a patient profile to receive calls";
      console.error(err);
    });
}
