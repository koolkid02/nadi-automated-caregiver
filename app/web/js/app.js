import { mountSetup } from "./setup.js";

async function loadCapabilities() {
  const res = await fetch("/api/capabilities");
  if (!res.ok) throw new Error("capabilities " + res.status);
  return res.json();
}

async function main() {
  try {
    const caps = await loadCapabilities();
    document.title = caps.title;
    document.getElementById("app-title").textContent = caps.title;
    document.getElementById("mode-badge").textContent = caps.demo ? "Demo mode" : "Live";
  } catch (err) {
    // Keep the safe "demo mode" defaults from the HTML if the API is unreachable.
    console.error(err);
  }
  mountSetup(document.getElementById("setup-pane"));
}

main();
