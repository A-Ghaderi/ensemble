// The live connection: an EventSource on /stream, plus our own reconnection so we can tell "server down" (show
// the offline banner, poll /health with backoff) from "token revoked" (sign out). After any gap we backfill the
// events we missed before reopening the stream, so the feed never has holes.

import { ApiError, api, healthy, ignore, streamUrl } from './api.js';
import { EVENT_TYPES } from './events.js';
import { notify, state } from './state.js';
import { ingest, loadAll } from './sync.js';

/** @typedef {import('./types.js').ConnState} ConnState */

const RETRY_MIN_MS = 2000;
const RETRY_MAX_MS = 30000;

/** @type {EventSource | null} */
let es = null;
let streamFailures = 0;
/** @type {ReturnType<typeof setTimeout> | null} */
let retryTimer = null;
let retryDelay = RETRY_MIN_MS;

/** @param {ConnState} conn */
function setConn(conn) {
  state.conn = conn;
  notify('conn');
}

function closeStream() {
  if (es) {
    es.close();
    es = null;
  }
}

let attempt = 0;

/** Open the live stream from the last event we have (with a fresh single-use ticket). */
export async function connect() {
  closeStream();
  if (!state.started) return;
  setConn('connecting');
  const mine = ++attempt;
  let ticket;
  try {
    ({ ticket } = await api('POST', '/stream-ticket'));
  } catch {
    if (mine === attempt) probeAndReconnect(); // 401 → signed out; unreachable → the retry loop
    return;
  }
  if (mine !== attempt || !state.started) return; // a newer connect() or a sign-out won the race
  const src = new EventSource(streamUrl(state.lastEventId, ticket));
  es = src;
  src.onopen = () => {
    if (es !== src) return;
    streamFailures = 0;
    setConn('live');
  };
  /** @param {MessageEvent} msg */
  const onEvent = (msg) => {
    if (es !== src) return;
    let ev;
    try {
      ev = JSON.parse(msg.data);
    } catch {
      return;
    }
    if (ev && typeof ev.id === 'number') ingest(ev, true);
  };
  for (const t of EVENT_TYPES) src.addEventListener(t, onEvent);
  // our token was rotated or revoked while the stream was open: find out which (GET /me signs us out on 401)
  src.addEventListener('revoked', () => {
    if (es !== src) return;
    closeStream();
    probeAndReconnect();
  });
  src.onmessage = onEvent; // events without a named type
  src.onerror = () => {
    if (es !== src) return;
    // Take over reconnection ourselves (EventSource would retry blindly, even with a revoked token).
    closeStream();
    setConn('connecting');
    streamFailures += 1;
    probeAndReconnect();
  };
}

async function probeAndReconnect() {
  try {
    await api('GET', '/me'); // 401 → signed out; network error → serverDown() and the retry loop takes over
  } catch (e) {
    if (e instanceof ApiError && e.status && e.status !== 401) setTimeout(probeAndReconnect, 5000);
    return;
  }
  const delay = Math.min(1000 * 2 ** Math.min(streamFailures, 5), RETRY_MAX_MS);
  setTimeout(() => {
    if (!state.started || es) return;
    loadAll().then(connect).catch(ignore);
  }, delay);
}

/** The server can't be reached: close the stream, show the banner and retry with backoff. */
export function serverDown() {
  if (!state.started) return;
  closeStream();
  setConn('down');
  if (!retryTimer) scheduleRetry();
}

/** A request succeeded: leave the offline state if we were in it. */
export function serverUp() {
  if (state.conn === 'down') {
    retryDelay = RETRY_MIN_MS;
    setConn(es ? 'live' : 'connecting');
  }
}

function scheduleRetry() {
  if (retryTimer) clearTimeout(retryTimer);
  state.retryAt = Date.now() + retryDelay;
  retryTimer = setTimeout(() => {
    retryTimer = null;
    state.retryAt = 0;
    recover();
  }, retryDelay);
  retryDelay = Math.min(retryDelay * 2, RETRY_MAX_MS);
  notify('conn');
}

async function recover() {
  if (!state.started) return;
  notify('conn');
  if (!(await healthy())) {
    scheduleRetry();
    return;
  }
  try {
    await loadAll();
    retryDelay = RETRY_MIN_MS;
    connect();
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 401) && !retryTimer) scheduleRetry();
  }
}

/** "Retry now" from the offline banner. */
export function retryNow() {
  cancelRetry();
  retryDelay = RETRY_MIN_MS;
  recover();
}

function cancelRetry() {
  if (retryTimer) clearTimeout(retryTimer);
  retryTimer = null;
  state.retryAt = 0;
}

/** Stop everything (sign-out). */
export function disconnect() {
  closeStream();
  cancelRetry();
}
