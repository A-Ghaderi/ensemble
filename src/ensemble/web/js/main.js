// Entry point: mounts the shell and the views, wires routing, keyboard shortcuts, timers and live toasts, then
// signs in from the URL fragment or this tab's stored credentials.

import { configureApi, ignore } from './api.js';
import { mountAuth, resume, signOut } from './auth.js';
import { $ } from './dom.js';
import { hydrateIcons } from './components/icons.js';
import { refreshCountdowns, refreshTimes } from './components/time.js';
import { toast } from './components/toast.js';
import { toastFor } from './events.js';
import { navigate, setView, viewFromHash } from './router.js';
import { VIEWS, notify, state, subscribe } from './state.js';
import { serverDown, serverUp } from './stream.js';
import { onLiveEvent, refreshStatus, scheduleStatus } from './sync.js';
import { mountThemeToggles } from './theme.js';
import * as shell from './views/shell.js';
import * as overview from './views/overview.js';
import * as files from './views/files.js';
import * as activity from './views/activity.js';
import * as decisions from './views/decisions.js';
import * as messages from './views/messages.js';
import * as settings from './views/settings.js';

/**
 * The contract every view module implements.
 * @typedef {object} View
 * @property {string} name                 matches the section's data-view and the URL hash
 * @property {string} title
 * @property {string} subtitle
 * @property {import('./types.js').Topic[]} topics   store topics that trigger render()
 * @property {() => void} mount            wire event listeners on the view's static markup (once)
 * @property {(s: typeof state, changed: Set<import('./types.js').Topic>) => void} render
 */

/** In navigation order; keys 1–6 switch between them. */
const views = /** @type {View[]} */ ([overview, files, activity, decisions, messages, settings]);

const TICK_MS = 15000;
const PRESENCE_POLL_MS = 30000;

/** "/" focuses the current view's filter box, if it has one. */
const SEARCH_BOX = { files: '#claims-filter', decisions: '#dec-filter' };

/** @param {KeyboardEvent} e */
function onKey(e) {
  if (!state.started || e.metaKey || e.ctrlKey || e.altKey) return;
  const target = /** @type {HTMLElement | null} */ (e.target);
  if (target && (/^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName) || target.isContentEditable)) {
    if (e.key === 'Escape') target.blur();
    return;
  }
  const n = Number(e.key);
  if (n >= 1 && n <= VIEWS.length) {
    navigate(VIEWS[n - 1]);
    e.preventDefault();
  } else if (e.key === '/') {
    const box = SEARCH_BOX[/** @type {keyof SEARCH_BOX} */ (state.view)];
    if (box) {
      e.preventDefault();
      $(box).focus();
    }
  }
}

function startTimers() {
  setInterval(() => {
    refreshTimes();
    notify('clock');
  }, TICK_MS);
  setInterval(() => {
    if (refreshCountdowns() && state.started) scheduleStatus();
    if (state.conn === 'down') notify('conn'); // banner countdown
  }, 1000);
  setInterval(() => {
    // Presence (idle/expired sessions) is computed when status is read, so poll it even without events.
    if (state.started && state.conn !== 'down') refreshStatus().catch(ignore);
  }, PRESENCE_POLL_MS);
}

function boot() {
  configureApi({
    unauthorized: () => signOut('Your token was rejected for this project. Please sign in again.'),
    unreachable: serverDown,
    reachable: serverUp,
  });
  hydrateIcons();
  mountThemeToggles();
  mountAuth();

  shell.mount(views);
  subscribe(shell.topics, (changed) => shell.render(state, changed));
  for (const v of views) {
    v.mount();
    subscribe(v.topics, (changed) => v.render(state, changed));
  }

  onLiveEvent((ev) => {
    const t = toastFor(ev, state.me ? state.me.member.name : '');
    if (t) toast(t.kind, t.title, t.body, t.timeout);
  });
  window.addEventListener('hashchange', () => {
    const v = viewFromHash();
    if (v) setView(v);
  });
  document.addEventListener('keydown', onKey);
  startTimers();
  resume();
}

boot();
