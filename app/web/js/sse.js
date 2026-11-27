// One shared EventSource on /api/events for every module on the page.
// The server only rings a "doorbell"; modules re-read state over plain fetch, so a
// dropped connection is repaired by onReconnect (the browser retries on its own).

const handlers = new Map(); // event type -> [fn]
const reconnectFns = [];
let source = null;

function safe(fn, arg) {
  try {
    fn(arg);
  } catch (err) {
    console.error(err);
  }
}

function bind(type) {
  source.addEventListener(type, (event) => {
    let data = {};
    try {
      data = JSON.parse(event.data || "{}");
    } catch (err) {
      console.error(err);
    }
    for (const fn of handlers.get(type) || []) safe(fn, data);
  });
}

function ensureSource() {
  if (source) return;
  source = new EventSource("/api/events");
  // Fires on every open, including the first, so callers re-sync on reconnect.
  source.onopen = () => {
    for (const fn of reconnectFns) safe(fn);
  };
  for (const type of handlers.keys()) bind(type);
}

export function onEvent(type, fn) {
  const isNew = !handlers.has(type);
  if (isNew) handlers.set(type, []);
  handlers.get(type).push(fn);
  ensureSource();
  if (isNew && source) bind(type);
}

export function onReconnect(fn) {
  reconnectFns.push(fn);
  ensureSource();
}
