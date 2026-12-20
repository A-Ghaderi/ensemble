// Loads server data into the store and keeps it fresh: initial load, event ingestion (live or backfilled), and
// debounced re-fetches of whatever a live event invalidates (see `refresh` in events.js).

import { api, ignore } from './api.js';
import { specOf } from './events.js';
import { notify, state } from './state.js';

/** @typedef {import('./types.js').EventRecord} EventRecord */
/** @typedef {import('./types.js').TeamStatus} TeamStatus */
/** @typedef {import('./types.js').Me} Me */
/** @typedef {import('./events.js').Resource} Resource */

const MAX_EVENTS = 1500;
const BACKFILL_PAGE = 500;

export async function refreshStatus() {
  state.status = /** @type {TeamStatus} */ (await api('GET', '/status'));
  state.lastSync = Date.now();
  if (state.me && state.status.project) state.me.project = state.status.project;
  notify('status');
}

export async function refreshMe() {
  state.me = /** @type {Me} */ (await api('GET', '/me'));
  notify('me');
}

export async function refreshNotifications() {
  state.notifications = await api('GET', '/notifications?include_delivered=true&limit=100');
  notify('notifications');
}

export async function refreshDecisions() {
  state.decisions = await api('GET', '/decisions?include_superseded=true');
  notify('decisions');
}

/**
 * Debounce: many events in a burst cause one fetch.
 * @param {() => Promise<void>} fn
 * @param {number} ms
 */
function debounced(fn, ms) {
  /** @type {ReturnType<typeof setTimeout> | undefined} */
  let t;
  return () => {
    clearTimeout(t);
    t = setTimeout(() => fn().catch(ignore), ms);
  };
}

/** @type {Record<Resource, () => void>} */
const schedule = {
  status: debounced(refreshStatus, 400),
  notifications: debounced(refreshNotifications, 600),
  decisions: debounced(refreshDecisions, 400),
  me: debounced(refreshMe, 0),
};

/** Re-fetch team status soon (coalesced with other requests). */
export const scheduleStatus = schedule.status;

async function loadRecentEvents() {
  const rows = /** @type {EventRecord[]} */ (await api('GET', '/events?limit=200'));
  state.events = rows;
  state.lastEventId = rows.length ? rows[rows.length - 1].id : 0;
  state.feed.seenId = state.lastEventId;
}

/** Fetch events missed while disconnected (up to 5 000), or the recent history on first load. */
async function backfillEvents() {
  if (!state.lastEventId) {
    await loadRecentEvents();
    return;
  }
  for (let i = 0; i < 10; i++) {
    const rows = /** @type {EventRecord[]} */ (await api('GET', `/events?after=${state.lastEventId}&limit=${BACKFILL_PAGE}`));
    for (const ev of rows) ingest(ev, false);
    if (rows.length < BACKFILL_PAGE) break;
  }
}

/** Load (or reload after a disconnect) everything the dashboard shows. */
export async function loadAll() {
  await Promise.all([refreshStatus(), backfillEvents(), refreshNotifications(), refreshDecisions()]);
  notify('events', 'feed');
}

/** @type {Set<(ev: EventRecord) => void>} */
const liveListeners = new Set();

/**
 * Be told about each event as it arrives on the live stream (not about backfilled ones).
 * @param {(ev: EventRecord) => void} fn
 */
export function onLiveEvent(fn) {
  liveListeners.add(fn);
}

/**
 * Add an event to the log. Live events also trigger re-fetches of what they invalidate and live listeners.
 * @param {EventRecord} ev
 * @param {boolean} live
 */
export function ingest(ev, live) {
  if (ev.id <= state.lastEventId) return;
  state.events.push(ev);
  state.lastEventId = ev.id;
  if (state.events.length > MAX_EVENTS) state.events.splice(0, state.events.length - MAX_EVENTS);
  if (state.view === 'activity' && !state.feed.paused) state.feed.seenId = ev.id;
  if (!live) return;
  for (const r of specOf(ev.type).refresh) schedule[r]();
  for (const fn of liveListeners) fn(ev);
  notify('events');
}
