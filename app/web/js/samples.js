// Sample prescription viewer: pick a tile, see the photo next to one card per medicine.
// Every fixture string is untrusted OCR text: DOM is built with createElement/textContent only.

const FIELD_LABELS = {
  brand: "Brand",
  strength: "Strength",
  form: "Form",
  dose_count: "Dose count",
  pattern: "Pattern",
  food: "Food",
  duration_days: "Duration (days)",
};

const LEVEL_WORDS = { high: "high", medium: "medium", low: "low", none: "confidence not given" };

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function confidence(level) {
  const known = Object.prototype.hasOwnProperty.call(LEVEL_WORDS, level) ? level : "none";
  return el("span", "conf conf--" + known, LEVEL_WORDS[known]);
}

function medicineCard(medicine) {
  const card = el("section", "card");
  const header = el("div", "row");
  header.append(el("h3", "", medicine.title), confidence(medicine.fields.brand && medicine.fields.brand.level));
  card.append(header, el("p", "hint", medicine.summary));
  const list = el("dl", "kv");
  for (const [name, label] of Object.entries(FIELD_LABELS)) {
    const field = medicine.fields[name];
    if (!field) continue;
    const row = el("dd");
    row.append(el("span", "", field.display + " "), confidence(field.level));
    list.append(el("dt", "", label), row);
  }
  card.append(list);
  return card;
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

function photoColumn(tile) {
  const column = el("div", "sample-photo");
  if (!tile.has_image) {
    column.append(el("p", "muted", "Photo not added yet"));
    return column;
  }
  const opener = el("button", "thumb-btn");
  opener.type = "button";
  opener.setAttribute("aria-label", "Zoom the " + tile.label + " sample prescription");
  const img = el("img", "thumb");
  img.src = tile.image_url;
  img.alt = tile.label + " sample prescription";
  opener.append(img);
  opener.addEventListener("click", () => openZoom(tile, opener));
  column.append(opener, el("p", "hint", "Tap the photo to zoom"));
  return column;
}

function cardsColumn(view) {
  const column = el("div", "sample-cards stack");
  if (view.provenance) column.append(el("p", "hint", view.provenance.line));
  if (view.medicines.length === 0) column.append(el("p", "muted", "No medicines in this recorded output."));
  for (const medicine of view.medicines) column.append(medicineCard(medicine));
  return column;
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
  let selectedId = null;

  function showMessage(text) {
    detail.textContent = "";
    detail.append(el("p", "notice", text));
  }

  async function select(tile, button) {
    selectedId = tile.id;
    for (const other of tilesById.values()) {
      other.classList.remove("tile--selected");
      other.setAttribute("aria-pressed", "false");
    }
    button.classList.add("tile--selected");
    button.setAttribute("aria-pressed", "true");
    detail.textContent = "";
    detail.append(el("p", "muted", "Loading…"));
    try {
      const res = await fetch("/api/samples/" + encodeURIComponent(tile.id));
      if (selectedId !== tile.id) return; // a newer pick took over
      if (!res.ok) {
        showMessage("Could not load this sample (error " + res.status + ").");
        return;
      }
      const view = await res.json();
      if (selectedId !== tile.id) return;
      if (view.status !== "ok") {
        showMessage(view.message || "Nothing to show for this sample.");
        return;
      }
      detail.textContent = "";
      const layout = el("div", "sample-layout");
      layout.append(photoColumn(tile), cardsColumn(view));
      detail.append(layout);
    } catch (err) {
      if (selectedId === tile.id) showMessage("Could not reach the server.");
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
    })
    .catch((err) => {
      note.textContent = "Could not load the sample prescriptions.";
      console.error(err);
    });
}
