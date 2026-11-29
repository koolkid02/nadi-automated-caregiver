// The chat on the patient's phone (Phase 2.1): the sender taps a sample, answers the doubtful items one at a time by
// tap, and Nadi then calls the patient. Chat lines are text only and never spoken. Every string from the server is
// untrusted: DOM is built with createElement/textContent only. Messages carry stable ids, so a line that arrives in
// an answer and again in a refetch is drawn once.
import { onEvent } from "./sse.js";

const MAX_TYPED_CHARS = 1000;
const TYPED_URL = "/api/chat/typed";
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
  card.append(thread, samplesRow, replies, compose, notice);
  el.append(card);

  let current = null; // the last chat response drawn
  const seen = new Set();
  let busy = false;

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
        say("This chat is out of date. Showing the latest.");
        await refresh();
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
      if (url === TYPED_URL) box.value = "";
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
    if (text) send(TYPED_URL, { text });
  });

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
    // Typed medicines start a new prescription: only when none is open (nothing yet, saved, or refused).
    compose.hidden = !(chat.stage === "empty" || chat.stage === "agreed" || chat.stage === "refused");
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
