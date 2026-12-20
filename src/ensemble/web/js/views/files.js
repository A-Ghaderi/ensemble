// Files: the active claims table (filterable, releasable), hot files of the last 24 h, and per-file lookup.

import { api, ApiError } from '../api.js';
import { $, fill, h } from '../dom.js';
import { isGlob, matches, plural } from '../format.js';
import { avatar, person } from '../components/avatar.js';
import { badge, chipList, pathChip, pathLink } from '../components/chips.js';
import { emptyItem, emptyState } from '../components/empty.js';
import { toast } from '../components/toast.js';
import { countdownEl, timeEl } from '../components/time.js';
import { onLookup, openLookup } from '../router.js';
import { notify, state } from '../state.js';
import { refreshStatus } from '../sync.js';

/** @typedef {import('../types.js').Topic} Topic */
/** @typedef {import('../types.js').Claim} Claim */
/** @typedef {import('../types.js').TeamStatus} TeamStatus */
/** @typedef {import('../types.js').FileHistory} FileHistory */
/** @typedef {import('../dom.js').Child} Child */
/** @typedef {typeof import('../state.js').state} State */

export const name = 'files';
export const title = 'Files';
export const subtitle = 'Claims, hot spots and per-file history';
/** @type {Topic[]} */
export const topics = ['status', 'me', 'ui', 'lookup'];

export function mount() {
  $('#claims-filter').addEventListener('input', (/** @type {InputEvent} */ e) => {
    state.ui.claimFilter = /** @type {HTMLInputElement} */ (e.target).value;
    notify('ui');
  });
  $('#lookup-form').addEventListener('submit', (/** @type {SubmitEvent} */ e) => {
    e.preventDefault();
    lookup($('#lookup-path').value);
  });
  onLookup((path) => {
    $('#lookup-path').value = path;
    lookup(path);
  });
}

/**
 * @param {State} s
 * @param {Set<Topic>} changed
 */
export function render(s, changed) {
  if (s.status && (changed.has('status') || changed.has('me') || changed.has('ui'))) renderClaims(s.status, s);
  if (s.status && changed.has('status')) renderHot(s.status);
  if (changed.has('lookup')) renderLookup(s.lookup);
}

// ------------------------------------------------------------------ claims

/** @param {Claim} a @param {Claim} b */
const byModeThenPattern = (a, b) =>
  (a.mode === b.mode ? 0 : a.mode === 'exclusive' ? -1 : 1) || a.pattern.localeCompare(b.pattern);

/**
 * @param {TeamStatus} st
 * @param {State} s
 */
function renderClaims(st, s) {
  const q = s.ui.claimFilter.trim().toLowerCase();
  const all = st.claims.slice().sort(byModeThenPattern);
  const list = q ? all.filter((c) => matches([c.pattern, c.symbol, c.member_name, c.reason, c.mode, c.source], q)) : all;
  $('#claims-count').textContent = q ? `${list.length} of ${all.length}` : plural(all.length, 'active claim');
  const box = $('#claims');
  if (!list.length) {
    fill(box, emptyState(q ? 'No claims match this filter' : 'No active claims',
      q ? null : 'Claims are leases on paths; agents take soft ones automatically when they edit.'));
    return;
  }
  const me = s.me ? s.me.member : null;
  const canRelease = (/** @type {Claim} */ c) => me && (me.role === 'admin' || c.member_id === me.id);
  const head = ['Pattern', 'Member', 'Mode', 'Source', 'Reason', 'Expires', ''];
  fill(box, h('table', null,
    h('thead', null, h('tr', null, head.map((t) => h('th', { scope: 'col' }, t || h('span', { class: 'sr-only' }, 'Actions'))))),
    h('tbody', null, list.map((c) => h('tr', null,
      h('td', null, isGlob(c.pattern) ? h('span', { class: 'path' }, c.pattern) : pathLink(c.pattern),
        c.symbol ? [' ', h('span', { class: 'sym' }, `:: ${c.symbol}`)] : null),
      h('td', null, person(c.member_name)),
      h('td', null, badge(c.mode, c.mode)),
      h('td', null, h('span', { class: 'muted' }, c.source)),
      h('td', { class: 'reason' }, c.reason || h('span', { class: 'muted' }, '—')),
      h('td', null, countdownEl(c.expires_at)),
      h('td', { class: 'num' }, canRelease(c) ? h('button', {
        type: 'button', class: 'btn btn-sm btn-ghost btn-danger', 'aria-label': `Release claim on ${c.pattern}`,
        onclick: (/** @type {MouseEvent} */ e) => releaseClaim(c, /** @type {HTMLButtonElement} */ (e.currentTarget)),
      }, 'Release') : null))))));
}

/**
 * Release a claim; someone else's (admins only) needs confirmation because they get notified.
 * @param {Claim} c
 * @param {HTMLButtonElement} btn
 */
async function releaseClaim(c, btn) {
  const own = state.me && c.member_id === state.me.member.id;
  if (!own && !window.confirm(`Release ${c.member_name}'s ${c.mode} claim on ${c.pattern}? They will be notified.`)) return;
  btn.disabled = true;
  try {
    const r = /** @type {{released: number}} */ (await api('POST', '/claims/release', { claim_ids: [c.id] }));
    toast('ok', r.released ? `Released claim on ${c.pattern}` : 'Claim was already released');
    await refreshStatus();
  } catch (e) {
    btn.disabled = false;
    if (e instanceof ApiError && e.status) toast('error', 'Could not release claim', e.detail);
  }
}

// ------------------------------------------------------------------ hot files

/** @param {TeamStatus} st */
function renderHot(st) {
  const box = $('#hot');
  const files = st.hot_files;
  if (!files.length) {
    fill(box, emptyItem('No edits in the last 24 hours'));
    return;
  }
  const max = Math.max(...files.map((f) => f.edits || 0), 1);
  fill(box, files.map((f) => h('li', { class: 'hot-item' },
    h('div', { class: 'hot-path' },
      h('button', { type: 'button', class: 'linkish', title: f.path, onclick: () => openLookup(f.path) }, f.path),
      h('span', { class: 'muted small' }, 'last ', timeEl(f.last_at))),
    h('div', { class: 'bar', role: 'img', 'aria-label': `${f.edits} edits` },
      h('span', { style: `width:${Math.max(4, Math.round((f.edits / max) * 100))}%` })),
    h('div', { class: 'hot-n' }, h('span', { class: 'avatars' }, (f.members || []).slice(0, 4).map((m) => avatar(m, 'sm'))), plural(f.edits, 'edit')))));
}

// ------------------------------------------------------------------ lookup

/**
 * Fetch and show everything known about one file.
 * @param {string} path
 */
async function lookup(path) {
  path = String(path || '').trim();
  if (!path) return;
  const box = $('#lookup-result');
  fill(box, h('p', { class: 'muted small' }, 'Loading…'));
  try {
    state.lookup = /** @type {FileHistory} */ (await api('GET', `/files?path=${encodeURIComponent(path)}`));
    notify('lookup');
  } catch (e) {
    if (e instanceof ApiError && e.status) fill(box, h('p', { class: 'form-error' }, e.detail));
  }
}

/**
 * @param {string} heading
 * @param {number} count
 * @param {Child} body
 */
const section = (heading, count, body) => h('section', { class: 'lookup-section' }, h('h3', null, `${heading} · ${count}`), body);

/** @param {string} t */
const none = (t) => h('p', { class: 'muted small' }, t);

/**
 * @param {Child[]} rows
 * @param {string} emptyText
 */
const rowsOr = (rows, emptyText) => (rows.length ? h('div', null, rows) : none(emptyText));

/** @param {FileHistory | null} r */
function renderLookup(r) {
  const box = $('#lookup-result');
  if (!r) {
    box.replaceChildren();
    return;
  }
  const imports = r.imports || [];
  const row = (/** @type {Child[]} */ ...kids) => h('div', { class: 'lookup-row' }, kids);
  fill(box,
    h('div', { class: 'lookup-head' }, h('span', { class: 'path' }, r.path),
      h('span', { class: 'muted small' }, `${plural(r.claims.length, 'claim')} · ${plural(r.recent_edits.length, 'edit')} · ${plural(r.dependents.length, 'dependent')}`)),
    section('Claims', r.claims.length, rowsOr(r.claims.map((c) => row(
      person(c.member_name), badge(c.mode, c.mode), h('span', { class: 'path grow' }, c.pattern, c.symbol ? ` :: ${c.symbol}` : ''),
      h('span', { class: 'muted small' }, 'expires in ', countdownEl(c.expires_at)))), 'Nobody holds a claim on this file.')),
    section('Recent edits', r.recent_edits.length, rowsOr(r.recent_edits.map((e) => row(
      person(e.member_name),
      h('span', { class: 'grow' }, (e.symbols || []).length ? h('span', { class: 'sym' }, e.symbols.join(', ')) : h('span', { class: 'muted' }, 'whole file'),
        e.tool ? h('span', { class: 'muted small' }, ` via ${e.tool}`) : null),
      h('span', { class: 'plus' }, `+${e.lines_added}`), h('span', { class: 'minus' }, `−${e.lines_removed}`),
      h('span', { class: 'muted small' }, timeEl(e.created_at)))), 'No recorded edits.')),
    section('Intents in scope', r.intents.length, rowsOr(r.intents.map((i) => row(
      person(i.member_name), badge(i.status, i.status), h('span', { class: 'grow' }, i.title))), 'No declared intent covers this file.')),
    section('Imported by (dependents)', r.dependents.length,
      r.dependents.length ? chipList(r.dependents, 30, (p) => pathChip(p)) : none('No known dependents.')),
    section('Imports', imports.length, imports.length ? chipList(imports, 30, (p) => pathChip(p)) : none('No imports recorded.')));
}
