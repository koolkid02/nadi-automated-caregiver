// Caregiver dashboard. Task 2 fills the profile and consent cards.
// DOM is built with createElement/textContent only.

export async function mountDashboard(el) {
  el.textContent = "";
  const heading = document.createElement("h2");
  heading.textContent = "Dashboard";
  const body = document.createElement("div");
  body.className = "stack";
  body.id = "dashboard-body";
  el.append(heading, body);

  let data = null;
  try {
    const res = await fetch("/api/patient");
    if (!res.ok) throw new Error("patient " + res.status);
    data = await res.json();
  } catch (err) {
    console.error(err);
    const notice = document.createElement("p");
    notice.className = "notice";
    notice.textContent = "Could not load the patient profile.";
    body.append(notice);
    return;
  }
  renderDashboard(body, data);
}

// Replaced with the real cards in the next task.
function renderDashboard(body, data) {
  const p = document.createElement("p");
  p.className = "muted";
  p.textContent = data.patient ? "Profile loaded." : "No patient profile yet";
  body.append(p);
}
