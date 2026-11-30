// Page router. One module serves every page; the path decides what mounts where.
import { mountHeader } from "./header.js";
import { mountSetup } from "./setup.js";
import { mountDashboard } from "./dashboard.js";
import { mountPhone } from "./phone.js";

export function route(pathname) {
  const caregiver = document.getElementById("caregiver-pane");
  if (caregiver) {
    if (pathname === "/dashboard") mountDashboard(caregiver);
    else mountSetup(caregiver); // "/caregiver" and "/setup"
  }
  const phonePane = document.getElementById("phone-pane");
  if (phonePane) mountPhone(phonePane, { fullScreen: pathname === "/phone" });
}

async function main() {
  // Header first: it sets the title from /api/capabilities and keeps the
  // safe "demo mode" default from the HTML if the API is unreachable.
  await mountHeader(document.getElementById("app-header"));
  route(location.pathname);
}

main();
