// Setup step 1: who Nadi calls, language, health notes, call times, alert contacts, daily routine.
// Reads and writes the profile only through ctx (ctx.profile, ctx.setProfile). Built with createElement / textContent only.
import { speak } from "./voice_io.js";

const NS = (window.NadiSetup = window.NadiSetup || {});

const CONDITIONS = ["Diabetes", "High blood pressure", "Kidney", "Heart", "Asthma"];
const DIET = ["Vegetarian", "Low salt", "Low sugar"];
const PHONE_TYPES = [{ value: "basic", label: "Basic phone" }, { value: "smartphone", label: "Smartphone" }];
const LANGUAGES = [{ value: "en", label: "English" }, { value: "hi", label: "Hindi" }];
const CALL_WINDOWS = [
  { value: "morning", label: "Morning 8–9" },
  { value: "lunch", label: "Lunch 1–2" },
  { value: "evening", label: "Evening 6–7" },
  { value: "night", label: "Night 8–9" },
];
const MEALS = [["breakfast", "Breakfast"], ["lunch", "Lunch"], ["dinner", "Dinner"], ["bedtime", "Bedtime"]];

let active = null; // { validate } for the step currently mounted

function sectionCard(...children) {
  const card = document.createElement("section");
  card.className = "cg-card setup-card";
  card.append(...children);
  return card;
}

NS.step1 = {
  mount(container, ctx) {
    const U = NS.util;
    const { el, button, svg } = U;
    const p = ctx.profile;
    const staticFields = [];
    const contactFields = [];
    const keep = (f) => { staticFields.push(f); return f.wrap; };
    const h2 = (text) => el("h2", "setup-h2", text);
    const label = (text) => el("div", "setup-label", text);
    const note = (text) => el("p", "setup-note", text);

    const stack = el("div", "setup-stack");

    // Who will Nadi call?
    const nameField = keep(U.textField({
      label: "Her name", value: p.patient.name, placeholder: "Full name", autocomplete: "off",
      validate: (v) => (U.isBlank(v) ? "Enter her name." : ""),
      onChange: (v) => ctx.setProfile({ patient: { name: v } }),
    }));
    const nickField = keep(U.textField({
      label: "What should Nadi call her?", value: p.patient.nickname, placeholder: "For example: Amma", autocomplete: "off",
      onChange: (v) => { ctx.setProfile({ patient: { nickname: v } }); ctx.refreshHeader(); },
    }));
    const phoneField = keep(U.textField({
      label: "Her phone number", value: p.patient.phone, placeholder: "+91 98765 43210", type: "tel", inputMode: "tel", autocomplete: "tel",
      validate: (v) => (U.isBlank(v) ? "Enter her phone number." : U.isPhone(v) ? "" : "This does not look like a phone number. Check the digits."),
      onChange: (v) => ctx.setProfile({ patient: { phone: v } }),
    }));
    const who = sectionCard(
      h2("Who will Nadi call?"),
      nameField, nickField, phoneField,
      label("Phone type"),
      U.segmented({ options: PHONE_TYPES, value: p.patient.phone_type, onChange: (v) => ctx.setProfile({ patient: { phone_type: v } }) }),
    );

    // Language, with the browser-side preview
    const hearNote = el("p", "setup-note setup-hear-note", null, { role: "status" });
    const hear = button("", async () => {
      hearNote.textContent = "";
      try {
        const res = await fetch("/api/setup/voice-preview?lang=" + encodeURIComponent(ctx.profile.patient.language));
        if (!res.ok) throw new Error("preview");
        const say = await res.json();
        await speak([say], hearNote);
      } catch (e) {
        hearNote.textContent = "Voice preview is not available right now.";
      }
    }, "secondary setup-full");
    hear.replaceChildren(svg(["M11 5L6 9H2v6h4l5 4V5z", "M15.5 8.5a5 5 0 010 7"]), document.createTextNode("Hear how Nadi sounds"));
    const language = sectionCard(
      h2("Language"),
      U.segmented({ options: LANGUAGES, value: p.patient.language, onChange: (v) => ctx.setProfile({ patient: { language: v } }) }),
      hear, hearNote,
    );

    // Health notes (new card, after Language)
    const allergies = U.chipEditor({
      values: p.health.allergies, placeholder: "Type an allergy", addLabel: "Add", hint: "food or medicine",
      onChange: (arr) => ctx.setProfile({ health: { allergies: arr } }),
    });
    const conditions = U.chipEditor({
      values: p.health.conditions, quick: CONDITIONS, placeholder: "Add another condition", addLabel: "Add",
      onChange: (arr) => ctx.setProfile({ health: { conditions: arr } }),
    });
    const diet = U.chipEditor({
      values: p.health.diet, quick: DIET, placeholder: "Add another diet rule", addLabel: "Add",
      onChange: (arr) => ctx.setProfile({ health: { diet: arr } }),
    });
    const doctorName = keep(U.textField({
      label: "Doctor's name", value: p.health.doctor.name, placeholder: "Doctor's name", autocomplete: "off",
      onChange: (v) => ctx.setProfile({ health: { doctor: { name: v } } }),
    }));
    const doctorPhone = keep(U.textField({
      label: "Doctor's phone", value: p.health.doctor.phone, placeholder: "Optional", type: "tel", inputMode: "tel",
      validate: (v) => (U.isBlank(v) || U.isPhone(v) ? "" : "This does not look like a phone number. Check the digits."),
      onChange: (v) => ctx.setProfile({ health: { doctor: { phone: v } } }),
    }));
    const healthCard = sectionCard(
      h2("Health notes"),
      label("Allergies"), allergies,
      label("Long-term conditions"), conditions,
      label("Diet"), diet,
      label("Doctor (optional)"), doctorName, doctorPhone,
      note("Nadi uses this to flag things to check with the doctor. It never diagnoses."),
    );

    // Best times to call, and quiet hours
    const quietFrom = U.timeField({ label: "From", value: p.quiet.from, onChange: (v) => ctx.setProfile({ quiet: { from: v } }) });
    const quietTo = U.timeField({ label: "To", value: p.quiet.to, onChange: (v) => ctx.setProfile({ quiet: { to: v } }) });
    const quietRow = el("div", "setup-pair");
    quietRow.append(quietFrom, quietTo);
    quietRow.hidden = !p.quiet.enabled; // the From / To times show only while quiet hours are on
    const quietSwitch = U.switchRow({
      title: "Quiet hours", desc: "Nadi won't call during these hours", checked: !!p.quiet.enabled,
      onChange: (on) => { ctx.setProfile({ quiet: { enabled: on } }); quietRow.hidden = !on; },
    });
    const times = sectionCard(
      h2("Best times to call"),
      note("Nadi matches these to her medicine times after step 2."),
      U.toggleChips({ options: CALL_WINDOWS, selected: p.call_windows, onChange: (arr) => ctx.setProfile({ call_windows: arr }) }),
      quietSwitch,
      quietRow,
    );

    // Who gets alerts: contacts list
    const contactsBox = el("div", "setup-stack setup-contacts");
    const renderContacts = (focusLast) => {
      contactFields.length = 0;
      const rows = ctx.profile.contacts.map((c, i) => {
        const updateContact = (patch) => {
          const list = ctx.profile.contacts.map((x, j) => (j === i ? { ...x, ...patch } : x));
          ctx.setProfile({ contacts: list });
        };
        const nameF = U.textField({
          label: "Name", value: c.name, placeholder: "Name", autocomplete: "off",
          validate: (v) => (U.isBlank(v) ? "Enter a name." : ""),
          onChange: (v) => updateContact({ name: v }),
        });
        const phoneF = U.textField({
          label: "Phone", value: c.phone, placeholder: "Phone number", type: "tel", inputMode: "tel",
          validate: (v) => (U.isBlank(v) || U.isPhone(v) ? "" : "This does not look like a phone number. Check the digits."),
          onChange: (v) => updateContact({ phone: v }),
        });
        contactFields.push(nameF, phoneF);
        const remove = button("Remove", () => {
          ctx.setProfile({ contacts: ctx.profile.contacts.filter((_, j) => j !== i) });
          renderContacts(false);
        }, "secondary setup-remove");
        const row = el("div", "setup-contact");
        row.append(nameF.wrap, phoneF.wrap, remove);
        return row;
      });
      contactsBox.replaceChildren(...rows);
      if (focusLast && rows.length) contactsBox.lastElementChild.querySelector("input").focus();
    };
    const addContact = button("+ Add family member or neighbour", () => {
      ctx.setProfile({ contacts: [...ctx.profile.contacts, { name: "", phone: "" }] });
      renderContacts(true);
    }, "secondary setup-dashed");
    renderContacts(false);
    const alerts = sectionCard(h2("Who gets alerts?"), contactsBox, addContact);

    // Daily routine: four meal and bedtime times
    const routine = el("div", "setup-grid2");
    for (const [key, text] of MEALS) {
      routine.append(U.timeField({ label: text, value: p.meals[key], onChange: (v) => ctx.setProfile({ meals: { [key]: v } }) }));
    }
    const routineCard = sectionCard(h2("Daily routine"), routine);

    const info = el("div", "setup-info", "Nadi always says it's an automated assistant. It never uses a doctor's or family member's voice.");
    const next = button("Next: add prescription", () => { ctx.goNext(); }, "setup-primary");

    stack.append(who, language, healthCard, times, alerts, routineCard, info, next);
    container.replaceChildren(stack);

    active = {
      validate() {
        const all = [...staticFields, ...contactFields];
        let ok = true;
        let first = null;
        for (const f of all) {
          if (!f.check()) {
            ok = false;
            if (!first) first = f.input;
          }
        }
        if (first) first.focus();
        return ok;
      },
    };
  },
  validate() {
    return active ? active.validate() : true;
  },
};
