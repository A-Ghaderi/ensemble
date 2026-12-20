// Hash routing between the dashboard's views (#overview, #files, …) and cross-view navigation requests.

import { VIEWS, notify, state } from './state.js';

/** @typedef {import('./state.js').ViewName} ViewName */

/**
 * @param {string} name
 * @returns {name is ViewName}
 */
export const isView = (name) => /** @type {readonly string[]} */ (VIEWS).includes(name);

/** The view named by the URL hash, if any. */
export function viewFromHash() {
  const v = location.hash.replace(/^#/, '');
  return isView(v) ? v : null;
}

/**
 * Show a view (unknown names fall back to the overview).
 * @param {string} name
 */
export function setView(name) {
  state.view = isView(name) ? name : 'overview';
  if (state.view === 'activity' && !state.feed.paused) state.feed.seenId = state.lastEventId;
  notify('view');
}

/**
 * Navigate through the URL so back/forward work; the hashchange listener calls setView().
 * @param {string} name
 */
export function navigate(name) {
  location.hash = name;
}

/** @type {(path: string) => void} */
let lookupHandler = () => {};

/**
 * Register who answers "look up this file" (the files view).
 * @param {(path: string) => void} fn
 */
export function onLookup(fn) {
  lookupHandler = fn;
}

/**
 * Jump to the files view and look up `path` there.
 * @param {string} path
 */
export function openLookup(path) {
  navigate('files');
  setView('files');
  lookupHandler(path);
}
