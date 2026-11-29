// The chat on the patient's phone (Phase 2.1): the sender taps a sample, answers the doubtful items one at a time by
// tap, and Nadi then calls the patient. Chat lines are text only and never spoken. Every string from the server is
// untrusted: DOM is built with createElement/textContent only. Messages carry stable ids, so a line that arrives in
// an answer and again in a refetch is drawn once.
import { onEvent } from "./sse.js";
import { editor } from "./confirm.js";

const MAX_TYPED_CHARS = 1000;
const MAX_ANSWER_CHARS = 200;
const TYPED_URL = "/api/chat/typed";
const WAIT_FOR_CALL = "Wait until the call ends"; // the server's own answer to a change while a call is ringing
// Where "Change something" is offered: while a doubt is open, or once nothing is open and before the call is taken.
const CHANGE_STAGES = ["doubts", "ready", "not_now", "no_answer"];
const REFRESH_EVENTS = ["setup.changed", "call.ended", "schedule.changed"];

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}

function button(label, className, onClick) {
  const b = node("button", "btn " + className, label);
  b.type = "button";
  b.addEventListener("click", onClick);
  return b;
}

async function readJson(res) {
  if (!res.ok) throw new Error("chat " + res.status);
  return res.json();
}

export function mountChat(el) {
  el.textContent = "";
  const card = node("section", "card chat");
  card.setAttribute("aria-label", "Chat with Nadi");
  card.append(node("h2", "", "Chat"));
  const thread = node("div", "chat-thread");
  thread.setAttribute("aria-live", "polite");
  const samplesRow = node("div", "quick-replies");
  const replies = node("div", "quick-replies");
  const notice = node("p", "notice");
  notice.hidden = true;
  // The message box: the sender types the medicines (one per line) when no prescription is open.
  const compose = node("form", "chat-compose");
  const box = node("textarea", "chat-input");
  box.rows = 3;
  box.maxLength = MAX_TYPED_CHARS;
  box.setAttribute("aria-label", "Type the medicines");
  box.placeholder = "Type the medicines, one per line. Example: Dolo 650 1-0-1 after food 5 days";
  const sendTyped = node("button", "btn btn--primary", "Send");
  sendTyped.type = "submit";
  compose.append(box, sendTyped);
  const changeRow = node("div", "quick-replies");
  const panel = node("div", "chat-change");
  panel.hidden = true;
  card.append(thread, samplesRow, replies, compose, changeRow, panel, notice);
  el.append(card);

  let current = null; // the last chat response drawn
  const seen = new Set();
  let busy = false;
  let panelOpen = false; // the Change something panel
  let editing = null; // the medicine id whose editor is open
  let removing = null; // the medicine id whose Really remove? is showing
  let panelKey = "";

  function say(text) {
    notice.textContent = text;
    notice.hidden = !text;
  }

  function bubble(message) {
    const row = node("div", "chat-line chat-line--" + (message.who === "sender" ? "sender" : "nadi"));
    row.append(node("p", "hint", message.who === "sender" ? "You" : "Nadi"));
    const text = node("p", "caption", message.text);
    if (message.lang) text.lang = message.lang;
    row.append(text);
    if (message.label) row.append(node("p", "hint", message.label)); // the hand-written fixture label stays on the sample
    return row;
  }

  function setBusy(value) {
    busy = value;
    for (const b of card.querySelectorAll("button")) b.disabled = value;
    box.disabled = value;
  }

  async function conflict(res) {
    const problem = await res.json().catch(() => null);
    say(problem && problem.detail === WAIT_FOR_CALL ? WAIT_FOR_CALL : "This chat is out of date. Showing the latest.");
    await refresh();
  }

  // One change from the Change something panel: edit, remove or add. A refused field comes back as 422 {errors}.
  async function change(method, url, body, onInvalid) {
    if (busy) return;
    setBusy(true);
    say("");
    try {
      const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (res.status === 409) {
        await conflict(res);
        return;
      }
      if (res.status === 422) {
        const problem = await res.json().catch(() => null);
        if (problem && problem.errors && onInvalid) onInvalid(problem.errors);
        else say(problem && typeof problem.detail === "string" ? problem.detail : "Could not change that. Try again.");
        return;
      }
      if (!res.ok) throw new Error("chat " + res.status);
      editing = null;
      removing = null;
      panelOpen = false;
      draw(await res.json());
    } catch (err) {
      console.error(err);
      say("Could not change that. Try again.");
    } finally {
      setBusy(false);
    }
  }

  async function send(url, body) {
    if (busy) return;
    setBusy(true);
    say("");
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      if (res.status === 409) {
        await conflict(res);
        return;
      }
      if (res.status === 422) {
        // The server's own sentence says what to type instead (a message with no medicine name).
        const problem = await res.json().catch(() => null);
        say(problem && typeof problem.detail === "string" ? problem.detail : "Could not send that. Try again.");
        return;
      }
      if (!res.ok) throw new Error("chat " + res.status);
      const chat = await res.json();
      if (url === TYPED_URL || (body && body.type === "text")) box.value = "";
      draw(chat);
    } catch (err) {
      console.error(err);
      say("Could not send that. Try again.");
    } finally {
      setBusy(false);
    }
  }

  compose.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = box.value.trim();
    if (!text) return;
    if (answering(current)) {
      // A doubt is open: the words are an answer to it, understood by the server, never a new prescription.
      send("/api/chat/" + current.prescription_id + "/answer", {
        type: "text",
        value: text,
        expected_version: current.version,
      });
    } else send(TYPED_URL, { text });
  });

  function answering(chat) {
    return Boolean(chat) && chat.stage === "doubts" && !chat.edit_medicine_id;
  }

  function drawPanel(chat) {
    const allowed = CHANGE_STAGES.includes(chat.stage) && (chat.medicines || []).length > 0;
    if (!allowed) {
      panelOpen = false;
      editing = null;
      removing = null;
    }
    if (chat.edit_medicine_id) {
      // A medicine was just added: its empty card waits for the form.
      panelOpen = true;
      editing = chat.edit_medicine_id;
    }
    changeRow.textContent = "";
    if (allowed) {
      changeRow.append(
        button(panelOpen ? "Close" : "Change something", "btn--ghost", () => {
          panelOpen = !panelOpen;
          editing = null;
          removing = null;
          drawPanel(current);
        }),
      );
    }
    const key = [chat.prescription_id, chat.version, panelOpen, editing, removing].join("|");
    if (key === panelKey) return; // a refetch of the same chat keeps what the sender is typing
    panelKey = key;
    panel.textContent = "";
    panel.hidden = !(allowed && panelOpen);
    if (panel.hidden) return;
    const base = "/api/chat/" + chat.prescription_id + "/medicines";
    for (const medicine of chat.medicines) {
      const row = node("div", "chat-change-row");
      row.append(node("p", "caption", medicine.title));
      if (editing === medicine.id) {
        row.append(
          editor(
            medicine,
            (fields, showErrors) =>
              change(
                "POST",
                base + "/" + encodeURIComponent(medicine.id) + "/edit",
                { fields, expected_version: chat.version },
                showErrors,
              ),
            () => {
              editing = null;
              panelKey = "";
              drawPanel(current);
            },
          ),
        );
      } else {
        const actions = node("div", "quick-replies");
        if (!medicine.locked) {
          actions.append(
            button("Edit", "btn--ghost", () => {
              editing = medicine.id;
              removing = null;
              drawPanel(current);
            }),
          );
        }
        actions.append(
          button(removing === medicine.id ? "Really remove?" : "Remove", "btn--ghost", () => {
            if (removing !== medicine.id) {
              // Two taps: the first only asks.
              removing = medicine.id;
              drawPanel(current);
              return;
            }
            change("DELETE", base + "/" + encodeURIComponent(medicine.id), { expected_version: chat.version });
          }),
        );
        row.append(actions);
      }
      panel.append(row);
    }
    if (!editing) {
      panel.append(
        button("Add a missed medicine", "btn--ghost", () =>
          change("POST", base, { expected_version: chat.version }),
        ),
      );
    }
  }

  function drawSamples(tiles) {
    samplesRow.textContent = "";
    for (const tile of tiles) {
      if (!tile.has_fixture) continue;
      samplesRow.append(
        button("Send sample: " + tile.label, "btn--primary", () => send("/api/chat/sample/" + encodeURIComponent(tile.id))),
      );
    }
  }

  async function loadSamples() {
    try {
      const data = await readJson(await fetch("/api/samples"));
      drawSamples(data.samples || []);
    } catch (err) {
      console.error(err);
      say("Could not load the sample prescriptions.");
    }
  }

  function draw(chat) {
    if (current && chat.prescription_id !== current.prescription_id) {
      thread.textContent = "";
      seen.clear();
      panelOpen = false;
      editing = null;
      removing = null;
      panelKey = "";
    }
    for (const message of chat.messages) {
      if (seen.has(message.id)) continue;
      seen.add(message.id);
      thread.append(bubble(message));
    }
    current = chat;
    replies.textContent = "";
    for (const reply of chat.quick_replies) {
      replies.append(
        button(reply.label, "btn--primary", () => {
          if (reply.kind === "call") send("/api/chat/" + chat.prescription_id + "/call");
          else
            send("/api/chat/" + chat.prescription_id + "/answer", {
              type: "choice",
              value: reply.id,
              medicine_id: reply.medicine_id,
              expected_version: chat.version,
            });
        }),
      );
    }
    // Samples are offered when there is no chat yet and after the schedule is saved (a new prescription).
    samplesRow.hidden = !(chat.stage === "empty" || chat.stage === "agreed");
    // Typed medicines start a new prescription: only when none is open (nothing yet, saved, or refused). While a doubt
    // is open the same box answers it.
    const typedMedicines = chat.stage === "empty" || chat.stage === "agreed" || chat.stage === "refused";
    compose.hidden = !(typedMedicines || answering(chat));
    box.maxLength = typedMedicines ? MAX_TYPED_CHARS : MAX_ANSWER_CHARS;
    const label = typedMedicines ? "Type the medicines" : "Type your answer";
    box.setAttribute("aria-label", label);
    box.placeholder = typedMedicines
      ? "Type the medicines, one per line. Example: Dolo 650 1-0-1 after food 5 days"
      : "Or type your answer";
    drawPanel(chat);
    thread.hidden = chat.messages.length === 0 && seen.size === 0;
  }

  async function refresh() {
    try {
      draw(await readJson(await fetch("/api/chat/state")));
    } catch (err) {
      console.error(err);
      say("Could not load the chat.");
    }
  }

  for (const type of REFRESH_EVENTS) onEvent(type, refresh);
  loadSamples();
  refresh();
  return { refresh };
}
