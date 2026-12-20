// The frame around the views: sidebar (project, nav with counters, connection, signed-in member), top bar
// (view title, policy, last sync) and the offline banner. Also shows/hides view sections on navigation.

import { $, $$, fill, h } from '../dom.js';
import { avatar } from '../components/avatar.js';
import { badge } from '../components/chips.js';
import { recentConflicts } from '../events.js';
import { retryNow } from '../stream.js';

/** @typedef {import('../types.js').Topic} Topic */
/** @typedef {typeof import('../state.js').state} State */
/** @typedef {{name: string, title: string, subtitle: string}} ViewMeta */

const CONN_LABEL = { live: 'Live', down: 'Offline', connecting: 'Connecting…' };

/** @type {Record<string, ViewMeta>} */
let meta = {};

/** @type {Topic[]} */
export const topics = ['me', 'status', 'view', 'conn', 'events', 'feed', 'decisions', 'notifications', 'clock'];

/**
 * @param {ViewMeta[]} views titles and subtitles of the routed views
 */
export function mount(views) {
  meta = Object.fromEntries(views.map((v) => [v.name, v]));
  $('#banner-retry').addEventListener('click', retryNow);
}

/**
 * @param {State} s
 * @param {Set<Topic>} changed
 */
export function render(s, changed) {
  const any = (/** @type {Topic[]} */ ...t) => t.some((x) => changed.has(x));
  if (any('me', 'status')) renderIdentity(s);
  if (any('me', 'status', 'clock')) renderSynced(s);
  if (any('view')) renderRoute(s);
  if (any('conn')) renderConnection(s);
  if (any('status', 'events', 'feed', 'decisions', 'notifications', 'view', 'clock')) renderBadges(s);
}

/** @param {State} s */
function renderIdentity(s) {
  const proj = (s.status && s.status.project) || (s.me && s.me.project) || null;
  $('#project-name').textContent = (proj && proj.name) || '—';
  document.title = proj && proj.name ? `${proj.name} · Ensemble` : 'Ensemble';
  const pol = (proj && proj.settings && proj.settings.policy) || '—';
  const pill = $('#policy-pill');
  pill.textContent = pol;
  pill.dataset.policy = pol;
  if (s.me) {
    const m = s.me.member;
    fill($('#me'), avatar(m.name), h('span', { class: 'me-name', title: `${m.name} (${m.role})` }, m.name),
      m.role === 'admin' ? badge('admin', 'admin') : null);
  }
}

/** @param {State} s */
function renderSynced(s) {
  const el = $('#synced');
  if (!s.lastSync) {
    el.textContent = '';
    return;
  }
  const d = Math.round((Date.now() - s.lastSync) / 1000);
  el.textContent = d < 5 ? 'synced just now' : `synced ${d < 60 ? d + 's' : Math.floor(d / 60) + 'm'} ago`;
}

/** @param {State} s */
function renderRoute(s) {
  for (const sec of $$('.view')) sec.hidden = sec.dataset.view !== s.view;
  for (const a of $$('.nav a')) {
    if (a.dataset.view === s.view) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  const m = meta[s.view];
  if (m) {
    $('#view-title').textContent = m.title;
    $('#view-sub').textContent = m.subtitle;
  }
}

/** @param {State} s */
function renderConnection(s) {
  $('#conn').dataset.state = s.conn;
  $('#conn-label').textContent = CONN_LABEL[s.conn];
  const banner = $('#banner');
  banner.hidden = s.conn !== 'down' || !s.started;
  if (banner.hidden) return;
  const secs = Math.max(0, Math.ceil((s.retryAt - Date.now()) / 1000));
  $('#banner-text').textContent = s.retryAt
    ? `Can't reach the Ensemble server. Retrying in ${secs}s…`
    : "Can't reach the Ensemble server. Reconnecting…";
}

/**
 * @param {string} name
 * @param {number} value hidden when 0
 * @param {string} [cls] colour: "alert" or "accent"
 */
function setBadge(name, value, cls) {
  const el = $(`[data-badge="${name}"]`);
  if (!el) return;
  el.hidden = !value;
  if (!value) return;
  el.textContent = value > 99 ? '99+' : String(value);
  el.className = `nav-badge ${cls || ''}`.trim();
}

/** @param {State} s */
function renderBadges(s) {
  if (!s.started) return;
  setBadge('overview', recentConflicts(s.events, 3600).length, 'alert');
  setBadge('files', s.status ? s.status.claims.length : 0);
  setBadge('activity', s.view === 'activity' ? 0 : s.events.filter((e) => e.id > s.feed.seenId).length, 'accent');
  setBadge('decisions', s.decisions ? s.decisions.filter((d) => d.status === 'active').length : 0);
  setBadge('messages', s.notifications.filter((n) => !n.delivered_at).length, 'accent');
}
