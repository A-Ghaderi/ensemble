// Messages: compose a message to a teammate's agents (or everyone), the team channel, and the read-only list of
// notifications Ensemble queued for the signed-in member's agents.

import { api, ApiError } from '../api.js';
import { $, fill, h, inlineCode, showError } from '../dom.js';
import { localDateTime, plural } from '../format.js';
import { avatar } from '../components/avatar.js';
import { badge } from '../components/chips.js';
import { emptyItem } from '../components/empty.js';
import { icon } from '../components/icons.js';
import { toast } from '../components/toast.js';
import { timeEl } from '../components/time.js';

/** @typedef {import('../types.js').Topic} Topic */
/** @typedef {import('../types.js').Notification} Notification */
/** @typedef {typeof import('../state.js').state} State */

export const name = 'messages';
export const title = 'Messages';
export const subtitle = 'Talk to teammates through their agents';
/** @type {Topic[]} */
export const topics = ['status', 'me', 'events', 'notifications'];

const CHANNEL_LIMIT = 50;

const KIND_LABEL = {
  message: 'message', edit_impact: 'edit impact', intent_overlap: 'intent overlap', claim_overlap: 'claim overlap',
  blocked_attempt: 'blocked attempt', handoff_request: 'handoff request', handoff: 'handoff', decision: 'decision',
  claim_released: 'claim released',
};

export function mount() {
  const form = $('#msg-form');
  form.addEventListener('submit', submit);
  $('#msg-body').addEventListener('keydown', (/** @type {KeyboardEvent} */ e) => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      form.requestSubmit();
    }
  });
}

/**
 * @param {State} s
 * @param {Set<Topic>} changed
 */
export function render(s, changed) {
  if (changed.has('status') || changed.has('me')) renderRecipients(s);
  if (changed.has('events')) renderChannel(s);
  if (changed.has('notifications')) renderInbox(s);
}

/** @param {State} s */
function renderRecipients(s) {
  const sel = $('#msg-to');
  if (!s.status || !s.me) return;
  const me = s.me.member;
  const prev = sel.value || 'all';
  const others = s.status.members.filter((m) => m.id !== me.id);
  const key = others.map((m) => m.name).join('|');
  if (sel.dataset.key === key) return; // unchanged; keep focus and selection
  sel.dataset.key = key;
  fill(sel, h('option', { value: 'all' }, `Everyone (${others.length})`), others.map((m) => h('option', { value: m.name }, m.name)));
  sel.value = Array.from(/** @type {HTMLSelectElement} */ (sel).options).some((o) => o.value === prev) ? prev : 'all';
}

/** @param {State} s */
function renderChannel(s) {
  const box = $('#channel');
  const msgs = s.events.filter((e) => e.type === 'message').slice(-CHANNEL_LIMIT).reverse();
  if (!msgs.length) {
    fill(box, emptyItem('No messages yet'));
    return;
  }
  fill(box, msgs.map((e) => {
    const p = e.payload || {};
    return h('li', { class: 'msg' }, avatar(e.actor, ''),
      h('div', null,
        h('div', { class: 'msg-head' }, h('strong', null, e.actor || '?'), '→', h('strong', null, p.to === 'all' ? 'everyone' : p.to || '?'), '·', timeEl(e.created_at)),
        h('p', { class: 'msg-body' }, p.body || '')));
  }));
}

/** @param {Notification} n */
function glyphFor(n) {
  if (n.kind === 'message') return 'message';
  if (n.kind === 'decision') return 'decision';
  return n.severity === 'high' || n.severity === 'block' ? 'alert' : 'bell';
}

/** @param {State} s */
function renderInbox(s) {
  const box = $('#inbox');
  const list = s.notifications.slice().reverse();
  const unread = list.filter((n) => !n.delivered_at).length;
  $('#inbox-count').textContent = list.length ? `${unread} pending · ${list.length} total` : '';
  if (!list.length) {
    fill(box, emptyItem('Nothing for you', 'Conflict alerts, messages and handoff requests for your agents show up here.'));
    return;
  }
  fill(box, list.map((n) => {
    const from = (n.ref || {}).by || (n.ref || {}).from;
    return h('li', { class: `notif${n.delivered_at ? '' : ' unread'}` },
      h('span', { class: 'notif-icon', dataset: { sev: n.severity } }, icon(glyphFor(n))),
      h('div', null,
        h('div', { class: 'notif-title' }, inlineCode(n.title)),
        n.body ? h('p', { class: 'notif-body' }, inlineCode(n.body)) : null,
        h('div', { class: 'notif-head' },
          badge(KIND_LABEL[/** @type {keyof KIND_LABEL} */ (n.kind)] || n.kind, ''), n.severity !== 'info' ? badge(n.severity, n.severity) : null,
          from ? ['from ', h('strong', null, from)] : null, '·', timeEl(n.created_at), '·',
          n.delivered_at
            ? h('span', { title: `Delivered ${localDateTime(n.delivered_at)}` }, 'delivered to agent')
            : h('span', null, 'pending delivery'))));
  }));
}

/** @param {SubmitEvent} ev */
async function submit(ev) {
  ev.preventDefault();
  const err = $('#msg-error');
  showError(err);
  const to = $('#msg-to').value || 'all';
  const body = $('#msg-body').value.trim();
  if (!body) {
    showError(err, 'Write a message first.');
    $('#msg-body').focus();
    return;
  }
  const btn = $('button[type="submit"]', $('#msg-form'));
  btn.disabled = true;
  try {
    const r = /** @type {{notifications: number}} */ (await api('POST', '/messages', { to, body }));
    $('#msg-body').value = '';
    toast('ok', 'Message sent', `Queued for ${plural(r.notifications, 'recipient')}.`);
  } catch (e) {
    if (e instanceof ApiError && e.status) showError(err, e.detail);
  } finally {
    btn.disabled = false;
  }
}
