// Signing in and out. The member token arrives in the URL fragment (`ensemble dashboard` opens
// `/#project=…&token=…`) or through the sign-in card, and is kept in sessionStorage: this tab only.

import { api, ApiError } from './api.js';
import { $, showError } from './dom.js';
import { toast } from './components/toast.js';
import { isView, setView, viewFromHash } from './router.js';
import { notify, resetSessionData, state } from './state.js';
import { connect, disconnect } from './stream.js';
import { loadAll } from './sync.js';
import { setTheme } from './theme.js';

/** @typedef {import('./types.js').Me} Me */

const KEY_PID = 'ensemble.project';
const KEY_TOKEN = 'ensemble.token';

/**
 * Take credentials (and optional `view`/`theme`) from the URL fragment, then remove them from the URL so the
 * token doesn't linger in history or get shared by copy-paste.
 * @returns {{token: string | null, project: string | null} | null} null when the fragment carries no token
 */
function readAuthFromHash() {
  const raw = location.hash.replace(/^#/, '');
  if (!/(^|&)token=/.test(raw)) return null;
  const p = new URLSearchParams(raw);
  const token = p.get('token');
  const project = p.get('project') || p.get('project_id') || p.get('pid');
  const view = p.get('view');
  const theme = p.get('theme');
  if (token) sessionStorage.setItem(KEY_TOKEN, token);
  if (project) sessionStorage.setItem(KEY_PID, project);
  if (theme === 'light' || theme === 'dark') setTheme(theme);
  history.replaceState(null, '', location.pathname + location.search + (view && isView(view) ? `#${view}` : ''));
  return { token, project };
}

/**
 * Show the sign-in card, prefilled with what this tab remembers.
 * @param {string} [message] why the user is here (error or "Signed out.")
 */
function showSignIn(message) {
  $('#app').hidden = true;
  $('#signin').hidden = false;
  showError($('#signin-error'), message);
  $('#signin-project').value = sessionStorage.getItem(KEY_PID) || state.pid || '';
  $('#signin-token').value = sessionStorage.getItem(KEY_TOKEN) || '';
  ($('#signin-project').value ? $('#signin-token') : $('#signin-project')).focus();
}

/**
 * Forget the token and all loaded data, and go back to the sign-in card.
 * @param {string} [message]
 */
export function signOut(message) {
  const wasStarted = state.started;
  state.started = false;
  disconnect();
  sessionStorage.removeItem(KEY_TOKEN);
  resetSessionData();
  notify('conn');
  if (wasStarted || message) showSignIn(message);
}

/**
 * Verify the credentials, then load the dashboard and go live.
 * @param {string} pid
 * @param {string} token
 */
async function start(pid, token) {
  state.pid = pid;
  state.token = token;
  /** @type {Me} */
  let me;
  try {
    me = await api('GET', '/me');
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) return; // signOut() already showed the sign-in card
    showSignIn(e instanceof ApiError && e.status !== 0 ? e.detail : "Can't reach the Ensemble server. Is it running?");
    return;
  }
  state.me = me;
  state.started = true;
  $('#signin').hidden = true;
  $('#app').hidden = false;
  setView(viewFromHash() || state.view);
  notify('me');
  try {
    await loadAll();
    connect();
  } catch (e) {
    if (e instanceof ApiError && e.status && e.status !== 401) toast('error', 'Failed to load dashboard data', e.detail);
  }
}

/** @param {SubmitEvent} ev */
async function submitSignIn(ev) {
  ev.preventDefault();
  const pid = $('#signin-project').value.trim();
  const token = $('#signin-token').value.trim();
  if (!pid || !token) {
    showError($('#signin-error'), 'Both the project id and a member token are required.');
    return;
  }
  const btn = $('#signin-submit');
  btn.disabled = true;
  btn.textContent = 'Connecting…';
  sessionStorage.setItem(KEY_PID, pid);
  sessionStorage.setItem(KEY_TOKEN, token);
  try {
    await start(pid, token);
  } finally {
    btn.disabled = false;
    btn.textContent = 'Open dashboard';
  }
}

/** Wire the sign-in card and the sign-out button. */
export function mountAuth() {
  $('#signin-form').addEventListener('submit', submitSignIn);
  $('#signout').addEventListener('click', () => signOut('Signed out.'));
}

/** Start with credentials from the URL fragment or this tab's storage, or ask for them. */
export function resume() {
  const fromHash = readAuthFromHash();
  const pid = (fromHash && fromHash.project) || sessionStorage.getItem(KEY_PID);
  const token = (fromHash && fromHash.token) || sessionStorage.getItem(KEY_TOKEN);
  if (pid && token) start(pid, token);
  else showSignIn(fromHash && fromHash.token && !pid ? 'Enter the project id for this token.' : '');
}
