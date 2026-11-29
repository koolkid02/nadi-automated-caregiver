// Patient profile form. DOM is built with createElement/textContent/input.value only.
const DEFAULT_TIMES = { breakfast: "08:00", lunch: "13:30", dinner: "20:30", bedtime: "22:00" };

function field(labelText, input, name) {
  const wrap = document.createElement("div");
  wrap.className = "field";
  const label = document.createElement("label");
  label.textContent = labelText;
  label.htmlFor = input.id;
  const err = document.createElement("div");
  err.className = "field-error";
  err.dataset.errorFor = name;
  wrap.append(label, input, err);
  return wrap;
}

function textInput(id, type, name) {
  const input = document.createElement("input");
  input.id = id;
  input.name = name;
  input.type = type;
  return input;
}

export function mountSetup(el) {
  el.textContent = "";
  const form = document.createElement("form");
  form.noValidate = true;

  const name = textInput("f-name", "text", "name");
  const phone = textInput("f-phone", "tel", "phone");
  phone.inputMode = "tel";
  phone.autocomplete = "tel";

  const language = document.createElement("select");
  language.id = "f-language";
  language.name = "language";
  for (const [value, text] of [["en", "English"], ["hi", "Hindi"]]) {
    const opt = document.createElement("option");
    opt.value = value;
    opt.textContent = text;
    language.append(opt);
  }

  const cgName = textInput("f-cg-name", "text", "caregiver_name");
  const cgPhone = textInput("f-cg-phone", "tel", "caregiver_phone");
  cgPhone.inputMode = "tel";
  cgPhone.autocomplete = "tel";

  const times = {};
  for (const key of Object.keys(DEFAULT_TIMES)) {
    const t = textInput("f-" + key, "time", key);
    t.step = 60;
    t.value = DEFAULT_TIMES[key];
    times[key] = t;
  }

  const consentCalls = textInput("f-consent-calls", "checkbox", "consent_calls");
  const consentView = textInput("f-consent-view", "checkbox", "consent_caregiver_view");
  const callsText = document.createElement("span");
  const viewText = document.createElement("span");

  form.append(
    field("Patient name", name, "name"),
    field("Patient phone", phone, "phone"),
    field("Language", language, "language"),
    field("Caregiver name", cgName, "caregiver_name"),
    field("Caregiver phone", cgPhone, "caregiver_phone"),
    field("Breakfast", times.breakfast, "breakfast"),
    field("Lunch", times.lunch, "lunch"),
    field("Dinner", times.dinner, "dinner"),
    field("Bedtime", times.bedtime, "bedtime"),
  );
  // D-06: the times need not be entered first. Nadi asks them on the setup call; the fields stay so a profile save never
  // resets the times that call collected.
  const mealHint = document.createElement("p");
  mealHint.className = "hint";
  mealHint.textContent = "Nadi also asks these on the setup call";
  form.append(mealHint);

  // Model-level meal-time errors (wrong order) arrive with loc "meal_times".
  const mealError = document.createElement("div");
  mealError.className = "field-error";
  mealError.dataset.errorFor = "meal_times";
  form.append(mealError);

  for (const [input, textEl] of [[consentCalls, callsText], [consentView, viewText]]) {
    const row = document.createElement("label");
    row.className = "consent-row";
    row.append(input, textEl);
    form.append(row);
  }

  const save = document.createElement("button");
  save.type = "submit";
  save.className = "btn btn--primary";
  save.textContent = "Save profile";
  const status = document.createElement("div");
  status.className = "status";
  status.setAttribute("aria-live", "polite");
  form.append(save, status);

  // The profile form lives in a card. There is one way to set up a prescription: the chat on the patient's phone. The
  // second card points to it (nothing here reads a photo or confirms a medicine).
  const card = document.createElement("section");
  card.className = "card";
  const heading = document.createElement("h2");
  heading.textContent = "Patient profile";
  card.append(heading, form);
  const setupCard = document.createElement("section");
  setupCard.className = "card";
  const setupHeading = document.createElement("h2");
  setupHeading.textContent = "Set up the prescription";
  const setupHint = document.createElement("p");
  setupHint.textContent = "Send the prescription in the chat on the patient's phone (right). On a phone, open the Phone page.";
  const phoneLink = document.createElement("a");
  phoneLink.className = "btn btn--primary";
  phoneLink.href = "/phone";
  phoneLink.textContent = "Open the Phone page";
  setupCard.append(setupHeading, setupHint, phoneLink);
  const stack = document.createElement("div");
  stack.className = "stack";
  stack.append(card, setupCard);
  el.append(stack);

  function clearErrors() {
    for (const e of form.querySelectorAll(".field-error")) e.textContent = "";
    status.textContent = "";
  }

  function fill(patient) {
    name.value = patient.name;
    phone.value = patient.phone;
    language.value = patient.language;
    cgName.value = patient.caregiver_name;
    cgPhone.value = patient.caregiver_phone;
    for (const key of Object.keys(DEFAULT_TIMES)) times[key].value = patient.meal_times[key];
    consentCalls.checked = patient.consent_calls;
    consentView.checked = patient.consent_caregiver_view;
  }

  fetch("/api/patient")
    .then((r) => r.json())
    .then((data) => {
      callsText.textContent = data.consent_texts.calls;
      viewText.textContent = data.consent_texts.caregiver_view;
      if (data.patient) fill(data.patient);
    })
    .catch((err) => {
      status.textContent = "Could not load the profile.";
      console.error(err);
    });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearErrors();
    const body = {
      name: name.value,
      phone: phone.value,
      language: language.value,
      caregiver_name: cgName.value,
      caregiver_phone: cgPhone.value,
      meal_times: Object.fromEntries(Object.keys(DEFAULT_TIMES).map((k) => [k, times[k].value])),
      consent_calls: consentCalls.checked,
      consent_caregiver_view: consentView.checked,
    };
    try {
      const res = await fetch("/api/patient", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (res.ok) {
        const data = await res.json();
        fill(data.patient);
        status.textContent = "Saved";
        return;
      }
      if (res.status === 422) {
        const data = await res.json();
        for (const d of data.detail || []) {
          const key = d.loc[d.loc.length - 1];
          const target = form.querySelector('[data-error-for="' + key + '"]');
          if (target) target.textContent = d.msg;
          else status.textContent = d.msg;
        }
        return;
      }
      status.textContent = "Could not save (error " + res.status + ").";
    } catch (err) {
      status.textContent = "Could not reach the server.";
      console.error(err);
    }
  });
}
