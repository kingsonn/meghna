/**
 * One line of what the page did, in the two places a session is ever read: the browser console, for
 * a person holding the phone, and the API's own log for everyone else.
 *
 * A phone is where this app breaks and the one place a console cannot be opened, so every stage the
 * door, the ear and the mouth go through is posted to `/api/client-log` and lands in the container
 * log beside the server's lines. A log never blocks, retries or throws, and it is capped: a looping
 * bug must not flood the log it is meant to explain.
 */
type Detail = Record<string, unknown>;

const ENDPOINT = '/api/client-log';
const MAX_EVENTS = 240;
const BATCH = 20;
/** Lines sent one at a time: the door is where a phone fails and it is over in seconds. */
const EAGER_EVENTS = 24;

let sent = 0;
let queue: Array<{ event: string; detail?: Detail; at: string }> = [];
let timer: ReturnType<typeof setTimeout> | null = null;

/** Log values are JSON-safe and short: an Error posted as `{}` explains nothing. */
function plain(detail?: Detail): Detail | undefined {
  if (!detail) return undefined;
  const out: Detail = {};
  for (const [key, value] of Object.entries(detail)) {
    if (value === undefined) continue;
    if (typeof value === 'string') out[key] = value.length > 200 ? `${value.slice(0, 200)}…` : value;
    else if (value === null || typeof value === 'number' || typeof value === 'boolean') out[key] = value;
    else if (value instanceof Error) out[key] = value.message.slice(0, 200);
    else out[key] = String(value).slice(0, 200);
  }
  return Object.keys(out).length ? out : undefined;
}

function flush(): void {
  timer = null;
  if (!queue.length) return;
  const events = queue;
  queue = [];
  try {
    void fetch(ENDPOINT, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ events }),
      keepalive: true,
    }).catch(() => undefined);
  } catch {
    // A log line is never worth an error to the page that sent it.
  }
}

if (typeof document !== 'undefined') {
  // A phone leaves a page without warning — backgrounded, swiped away, killed — so the tail goes out
  // as it goes. `keepalive` is what lets that last POST finish after the page is gone.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') flush();
  });
  window.addEventListener('pagehide', flush);
}

/** A `[voice]` line: the console now, the API's log in the next batch or on this call. */
export function log(event: string, detail?: Detail): void {
  const clean = plain(detail);
  if (clean) console.info(`[voice] ${event}`, clean);
  else console.info(`[voice] ${event}`);
  if (sent >= MAX_EVENTS) return;
  sent += 1;
  queue.push({ event, detail: clean, at: new Date().toISOString() });
  // The first lines of a session go out one by one: the door is where a phone fails and it is over in
  // seconds, so a page that dies there still tells the whole story. After that they ride in batches,
  // so a long session costs a handful of requests instead of one per line.
  if (queue.length >= BATCH || sent <= EAGER_EVENTS) {
    if (timer) clearTimeout(timer);
    flush();
    return;
  }
  timer ??= setTimeout(flush, 300);
}
