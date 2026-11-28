// Sample prescriptions: pick a tile and Nadi reads that prescription back, one medicine at a time.
// The confirmation screen itself lives in confirm.js; this module keeps the tiles, the photo zoom
// and the resume of a confirmation that was still open. Every string from the server is untrusted:
// DOM is built with createElement/textContent only.
import { mountConfirm } from "./confirm.js";
import { unlockAudio } from "./voice_io.js";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Full-screen zoom: tap anywhere or press Escape to close; focus goes back to the thumbnail.
function openZoom(tile, opener) {
  const overlay = el("div", "overlay");
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-modal", "true");
  overlay.setAttribute("aria-label", tile.label + " sample prescription, full size. Tap or press Escape to close.");
  overlay.tabIndex = -1;
  const img = el("img");
  img.src = tile.image_url;
  img.alt = tile.label + " sample prescription, full size";
  overlay.append(img);

  function close() {
    document.removeEventListener("keydown", onKey, true);
    overlay.remove();
    opener.focus();
  }
  function onKey(event) {
    if (event.key === "Escape") {
      event.preventDefault();
      close();
    }
  }
  overlay.addEventListener("click", close);
  document.addEventListener("keydown", onKey, true);
  document.body.append(overlay);
  overlay.focus();
}

export function mountSamples(el_) {
  el_.textContent = "";
  const card = el("section", "card");
  card.append(el("h2", "", "Sample prescriptions"));
  const note = el("p", "hint");
  const tilesRow = el("div", "sample-tiles");
  const detail = el("div", "sample-detail");
  detail.setAttribute("aria-live", "polite");
  card.append(note, tilesRow, detail);
  el_.append(card);

  const tilesById = new Map();

  function showMessage(text) {
    detail.textContent = "";
    detail.append(el("p", "notice", text));
  }

  let latest = 0; // a newer pick or resume takes over from a slower one

  // The photo on the confirmation screen opens the same full-screen zoom as the tiles.
  const zoom = (url, opener) => openZoom({ label: "Selected", image_url: url }, opener);

  function show(turn, speakIt) {
    detail.textContent = "";
    mountConfirm(detail, turn, { speak: speakIt, zoom });
  }

  async function select(tile, button) {
    unlockAudio(); // inside the tap: the read-back that follows may play audio
    const mine = ++latest;
    for (const other of tilesById.values()) {
      other.classList.remove("tile--selected");
      other.setAttribute("aria-pressed", "false");
    }
    button.classList.add("tile--selected");
    button.setAttribute("aria-pressed", "true");
    detail.textContent = "";
    detail.append(el("p", "muted", "Loading…"));
    try {
      const res = await fetch("/api/rx/sample/" + encodeURIComponent(tile.id), { method: "POST" });
      if (mine !== latest) return;
      const body = await res.json().catch(() => null);
      if (!res.ok) {
        const text = body && typeof body.detail === "string" ? body.detail : "Could not start this sample (error " + res.status + ").";
        showMessage(text);
        return;
      }
      show(body, true);
    } catch (err) {
      if (mine === latest) showMessage("Could not reach the server.");
      console.error(err);
    }
  }

  // A confirmation still in progress (page reload, container restart) picks up where it stopped.
  async function resume() {
    const mine = latest;
    try {
      const res = await fetch("/api/rx/active");
      if (res.status !== 200 || mine !== latest) return;
      const body = await res.json();
      if (mine !== latest || !body.awaiting) return;
      show(body, false);
    } catch (err) {
      console.error(err);
    }
  }

  function tileButton(tile) {
    const button = el("button", "tile");
    button.type = "button";
    button.setAttribute("aria-pressed", "false");
    if (tile.has_image) {
      const img = el("img", "tile__img");
      img.src = tile.image_url;
      img.alt = tile.label + " sample prescription";
      button.append(img);
    } else {
      button.append(el("span", "hint", "Photo not added yet"));
    }
    button.append(el("span", "", tile.label));
    button.addEventListener("click", () => select(tile, button));
    tilesById.set(tile.id, button);
    return button;
  }

  fetch("/api/samples")
    .then((r) => r.json())
    .then((data) => {
      note.textContent = data.note;
      for (const tile of data.samples) tilesRow.append(tileButton(tile));
      return resume();
    })
    .catch((err) => {
      note.textContent = "Could not load the sample prescriptions.";
      console.error(err);
    });
}
