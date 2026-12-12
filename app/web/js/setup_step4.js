// Setup step 4: family rules (check-ins, what to do when something is wrong, ordering) and the welcome call.
// Built with createElement / textContent only.
const NS = (window.NadiSetup = window.NadiSetup || {});

const PHONE_ICON = [
  "M22 16.9v3a2 2 0 01-2.2 2 19.8 19.8 0 01-8.6-3.1 19.5 19.5 0 01-6-6A19.8 19.8 0 012.1 4.2 2 2 0 014.1 2h3a2 2 0 012 1.7c.1.9.4 1.8.7 2.7a2 2 0 01-.5 2.1L8 9.8a16 16 0 006 6l1.3-1.3a2 2 0 012.1-.4c.9.3 1.8.6 2.7.7a2 2 0 011.7 2z",
];

const ORDER_MODES = [
  { value: "ask", label: "Ask me first" },
  { value: "budget", label: "Order within budget" },
];

let active = null;

function sectionCard(...children) {
  const card = document.createElement("section");
  card.className = "cg-card setup-card";
  card.append(...children);
  return card;
}

NS.step4 = {
  mount(container, ctx) {
    const U = NS.util;
    const { el, button, svg, textField, switchRow } = U;
    const p = ctx.profile;
    const rules = p.rules;
    const nick = (p.patient.nickname || "").trim();
    const who = nick || "she";
    const h2 = (text) => el("h2", "setup-h2", text);
    const note = (text) => el("p", "setup-note", text);
    const rule = (key) => (checked) => ctx.setProfile({ rules: { [key]: checked } });

    const stack = el("div", "setup-stack");

    const checkIns = sectionCard(
      h2("Daily check-ins"),
      switchRow({ title: "Medicine reminders", desc: "Calls at each dose time", checked: rules.reminders, onChange: rule("reminders") }),
      switchRow({ title: "Meals", desc: "Asks if she ate. Alerts you only if she skipped", checked: rules.meals, onChange: rule("meals") }),
      switchRow({ title: "Walk and water", desc: "Logged in Activity, no alerts", checked: rules.walk_water, onChange: rule("walk_water") }),
      switchRow({ title: "How she feels", desc: "Saved for the doctor visit summary", checked: rules.feeling, onChange: rule("feeling") }),
    );

    const trouble = sectionCard(
      h2("When something’s wrong"),
      switchRow({ title: "Missed dose", desc: "Nadi calls again after 15 min, then tells you", checked: rules.missed_dose_retry, onChange: rule("missed_dose_retry") }),
      switchRow({ title: "Urgent words", desc: "Chest pain, fall, breathless: alerts you at once, any hour", checked: rules.urgent_words, onChange: rule("urgent_words") }),
    );

    // Ordering: budget input only shows in "Order within budget" mode.
    const budgetField = textField({
      label: "Monthly budget",
      value: rules.budget === null || rules.budget === undefined ? "" : String(rules.budget),
      placeholder: "Amount in rupees",
      inputMode: "numeric",
      onChange: (v) => {
        const digits = v.replace(/\D/g, "");
        ctx.setProfile({ rules: { budget: digits ? parseInt(digits, 10) : null } });
      },
    });
    const pharmacyField = textField({
      label: "Pharmacy",
      value: rules.pharmacy,
      placeholder: "Pharmacy name",
      autocomplete: "off",
      onChange: (v) => ctx.setProfile({ rules: { pharmacy: v } }),
    });
    const budgetWrap = budgetField.wrap;
    const setBudgetVisible = (mode) => { budgetWrap.hidden = mode !== "budget"; };
    const demoHead = el("div", "setup-row-between");
    demoHead.append(h2("Ordering medicines"), el("span", "setup-demo", "DEMO"));
    const ordering = sectionCard(
      demoHead,
      el("div", "setup-label", `When ${who} asks to order on a call`),
      U.segmented({
        options: ORDER_MODES,
        value: rules.order_mode,
        onChange: (v) => {
          ctx.setProfile({ rules: { order_mode: v } });
          setBudgetVisible(v);
        },
      }),
      budgetWrap,
      pharmacyField.wrap,
      note("Only medicines on her confirmed prescription. Never habit-forming medicines. You’re told about every order."),
    );
    setBudgetVisible(rules.order_mode);

    const info = el("div", "setup-info", `Nadi never diagnoses. It tells you what ${who} said and what she missed.`);

    // Welcome call: save the profile, then ask the backend to start the call. Errors stay on screen.
    const errLine = el("p", "setup-form-error", null, { role: "alert" });
    let busy = false;
    const welcomeLabel = nick || (p.patient.name || "").trim();
    const welcome = button("", () => start(), "setup-welcome");
    welcome.replaceChildren(svg(PHONE_ICON, 18), document.createTextNode(welcomeLabel ? `Start with a welcome call to ${welcomeLabel}` : "Start with a welcome call"));
    const fail = (msg) => {
      busy = false;
      welcome.disabled = false;
      errLine.textContent = msg;
    };
    async function start() {
      if (busy) return;
      busy = true;
      welcome.disabled = true;
      errLine.textContent = "";
      try {
        const saved = await ctx.save();
        if (!saved) return fail("Could not save. Check your connection and try again.");
        const res = await ctx.api.welcomeCall();
        if (!res || !res.ok) return fail("Could not start the welcome call. Try again.");
        window.location.href = "/";
      } catch {
        fail("Could not start the welcome call. Try again.");
      }
    }

    const tail = el("p", "setup-caption", "Nadi introduces itself and asks her OK to call daily.");
    const back = button("Back", () => ctx.goBack(), "secondary setup-full");

    stack.append(checkIns, trouble, ordering, info, welcome, errLine, tail, back);
    container.replaceChildren(stack);

    active = {
      validate() {
        return true; // step 4 has no required fields; name and phone are checked on step 1
      },
    };
  },
  validate() {
    return active ? active.validate() : true;
  },
};
