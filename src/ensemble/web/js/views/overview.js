// Overview: key metrics, live agent sessions, the conflict radar and the intents board.

import { $, fill, h, inlineCode } from '../dom.js';
import { agentLabel, localDateTime, plural } from '../format.js';
import { avatar, person } from '../components/avatar.js';
import { badge, chipList, pathChip, pathLink, symbolChip } from '../components/chips.js';
import { emptyItem, emptyState } from '../components/empty.js';
import { icon } from '../components/icons.js';
import { timeEl } from '../components/time.js';
import { conflictSeverity, recentConflicts } from '../events.js';

/** @typedef {import('../types.js').Topic} Topic */
/** @typedef {import('../types.js').Intent} Intent */
/** @typedef {import('../types.js').Session} Session */
/** @typedef {import('../types.js').TeamStatus} TeamStatus */
/** @typedef {import('../dom.js').Child} Child */
/** @typedef {typeof import('../state.js').state} State */

export const name = 'overview';
export const title = 'Overview';
export const subtitle = 'Who is working on what, right now';
/** @type {Topic[]} */
export const topics = ['status', 'events'];

const RADAR_GROUPS = 20;

export function mount() {}

/**
 * @param {State} s
 * @param {Set<Topic>} changed
 */
export function render(s, changed) {
  if (s.status) renderKpis(s.status, s);
  renderRadar(s);
  if (changed.has('status') && s.status) {
    renderAgents(s.status);
    renderBoard(s.status);
  }
}

/**
 * @param {string} label
 * @param {number} value
 * @param {Child} sub
 * @param {boolean} [alert]
 */
function kpi(label, value, sub, alert) {
  return h('div', { class: `kpi${alert ? ' alert' : ''}`, role: 'listitem' },
    h('div', { class: 'kpi-label' }, label),
    h('div', { class: 'kpi-value' }, String(value)),
    h('div', { class: 'kpi-sub' }, sub));
}

/**
 * "2 blocked · 1 paused" with the first part highlighted when non-zero.
 * @param {number} n
 * @param {string} hot
 * @param {string} rest
 */
const highlight = (n, hot, rest) => (n ? [h('span', { class: 'hl' }, `${n} ${hot}`), ` · ${rest}`] : `${n} ${hot} · ${rest}`);

/**
 * @param {TeamStatus} st
 * @param {State} s
 */
function renderKpis(st, s) {
  const active = st.sessions.filter((x) => x.status === 'active').length;
  const ints = st.intents;
  const nBlocked = ints.filter((i) => i.status === 'blocked').length;
  const nPaused = ints.filter((i) => i.status === 'paused').length;
  const excl = st.claims.filter((c) => c.mode === 'exclusive').length;
  const conf = recentConflicts(s.events, 3600);
  const blocked = conf.filter((e) => e.type === 'conflict.blocked').length;
  const edits = st.hot_files.reduce((a, f) => a + (f.edits || 0), 0);
  const people = new Set(st.sessions.map((x) => x.member_id)).size;
  fill($('#kpis'),
    kpi('Active agents', active, `${st.sessions.length - active} idle · ${plural(people, 'person', 'people')}`),
    kpi('Active intents', ints.filter((i) => i.status === 'active').length, highlight(nBlocked, 'blocked', `${nPaused} paused`)),
    kpi('Claims', st.claims.length, highlight(excl, 'exclusive', `${st.claims.length - excl} soft`)),
    kpi('Conflicts · 1h', conf.length, blocked ? highlight(blocked, 'blocked', `${conf.length - blocked} warned`) : `${conf.length} warned`, blocked > 0),
    kpi('Edits · 24h', edits, `across ${plural(st.hot_files.length, 'file')}`));
}

/** @param {TeamStatus} st */
function renderAgents(st) {
  const box = $('#agents');
  const sessions = st.sessions.slice().sort((a, b) =>
    (a.status === 'active' ? 0 : 1) - (b.status === 'active' ? 0 : 1) || b.last_seen - a.last_seen);
  $('#agents-count').textContent = sessions.length ? plural(sessions.length, 'session') : '';
  if (!sessions.length) {
    fill(box, emptyState('No agents running', 'Sessions appear here when a teammate starts Claude Code, Codex or Cursor with Ensemble hooks installed.'));
    box.style.display = 'block';
    return;
  }
  box.style.display = '';
  fill(box, sessions.map((x) => agentCard(x, st)));
}

/**
 * @param {string} label
 * @param {Child} body
 */
const agentSection = (label, body) => h('div', { class: 'agent-section' }, h('span', { class: 'agent-label' }, label), body);

/**
 * @param {Session} x
 * @param {TeamStatus} st
 */
function agentCard(x, st) {
  const held = st.claims.filter((c) => c.session_id === x.id);
  const auto = held.filter((c) => c.source === 'auto');
  const manual = held.filter((c) => c.source !== 'auto');
  const intents = st.intents.filter((i) => i.session_id === x.id);
  return h('article', { class: `agent ${x.status}`, 'aria-label': `${x.member_name}'s ${agentLabel(x.agent)} session` },
    h('div', { class: 'agent-head' },
      avatar(x.member_name, 'lg'),
      h('div', { class: 'agent-who' },
        h('div', { class: 'agent-line' }, h('strong', null, x.member_name), badge(agentLabel(x.agent), 'kind'),
          h('span', { class: 'agent-state', title: `Last seen ${localDateTime(x.last_seen)}` },
            h('span', { class: `dot ${x.status}` }), x.status, ' · ', timeEl(x.last_seen))),
        x.branch ? h('span', { class: 'agent-meta' }, icon('branch'), h('span', { class: 'branch', title: x.branch }, x.branch)) : null)),
    x.focus ? h('p', { class: 'agent-focus', title: x.focus }, x.focus) : h('p', { class: 'agent-focus none' }, 'No focus shared yet'),
    auto.length ? agentSection('Editing now', chipList(auto.map((c) => c.pattern), 6, (p) => pathChip(p))) : null,
    manual.length ? agentSection('Claims', h('div', { class: 'chips' }, manual.slice(0, 6).map((c) =>
      pathChip(c.pattern + (c.symbol ? ` :: ${c.symbol}` : ''), { lock: c.mode === 'exclusive', cls: c.mode === 'exclusive' ? 'excl' : '' })))) : null,
    intents.length ? agentSection('Intents', intents.slice(0, 4).map((i) =>
      h('div', { class: 'agent-intent' }, badge(i.status, i.status), h('span', { title: i.title }, i.title)))) : null);
}

/** @param {State} s */
function renderRadar(s) {
  const box = $('#radar');
  const all = s.events.filter((e) => e.type.startsWith('conflict.')).reverse();
  if (!all.length) {
    fill(box, emptyItem('All clear', 'No warned or blocked edits yet.'));
    return;
  }
  // Collapse repeats (same agent retrying the same file) into one row with a count; newest first.
  /** @type {Map<string, {ev: import('../types.js').EventRecord, n: number}>} */
  const groups = new Map();
  for (const ev of all) {
    const key = `${ev.type}|${ev.actor}|${(ev.payload || {}).path}`;
    const g = groups.get(key);
    if (g) g.n += 1;
    else if (groups.size < RADAR_GROUPS) groups.set(key, { ev, n: 1 });
  }
  fill(box, Array.from(groups.values()).map(({ ev, n }) => {
    const p = ev.payload || {};
    const sev = conflictSeverity(ev);
    const conflicts = p.conflicts || [];
    return h('li', { class: 'radar-item' },
      h('div', { class: 'radar-top' },
        badge(sev === 'block' ? 'blocked' : sev, sev),
        p.path ? pathLink(p.path) : h('span', { class: 'path' }, '—'),
        n > 1 ? h('span', { class: 'badge', title: `${n} occurrences` }, `×${n}`) : null,
        h('span', { class: 'muted small' }, timeEl(ev.created_at))),
      h('div', { class: 'radar-who' }, person(ev.actor || 'unknown'), ev.type === 'conflict.blocked' ? ' — edit denied' : ' — warned'),
      conflicts.length ? h('div', { class: 'radar-msgs' }, conflicts.slice(0, 3).map((/** @type {any} */ c) => h('div', null, inlineCode(c.message || '')))) : null);
  }));
}

const BOARD_COLUMNS = [['active', 'Active'], ['blocked', 'Blocked'], ['paused', 'Paused']];

/** @param {TeamStatus} st */
function renderBoard(st) {
  fill($('#board'), BOARD_COLUMNS.map(([key, label]) => {
    const list = st.intents.filter((i) => i.status === key);
    return h('section', { class: 'col', 'aria-label': `${label} intents` },
      h('div', { class: 'col-head' }, badge(label, key), h('span', { class: 'count' }, String(list.length))),
      list.length ? list.map(intentCard) : emptyState(key === 'active' ? 'No active intents' : `Nothing ${key}`));
  }));
}

/** @param {Intent} i */
function intentCard(i) {
  return h('article', { class: 'intent' },
    h('div', { class: 'intent-title' }, i.implicit ? [badge('inferred', 'info'), ' '] : null, i.title),
    i.description && i.description !== i.title ? h('p', { class: 'intent-desc' }, i.description) : null,
    (i.scope || []).length ? chipList(i.scope, 6, (p) => pathChip(p)) : null,
    (i.symbols || []).length ? h('div', { class: 'chips' }, i.symbols.slice(0, 6).map(symbolChip)) : null,
    (i.signatures || []).length ? h('div', { class: 'intent-signatures' },
      i.signatures.slice(0, 4).map((s) => h('div', null, inlineCode(s)))) : null,
    i.handoff_note ? h('div', { class: 'handoff' }, 'Handoff: ', i.handoff_note) : null,
    h('div', { class: 'intent-foot' }, person(i.member_name), h('span', null, 'updated ', timeEl(i.updated_at))));
}
