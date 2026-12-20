// Settings: coordination policy and timing knobs (editable by admins), the member list and project facts.

import { api, ApiError } from '../api.js';
import { $, $$, fill, h, showError } from '../dom.js';
import { plural } from '../format.js';
import { avatar, person } from '../components/avatar.js';
import { badge } from '../components/chips.js';
import { icon } from '../components/icons.js';
import { toast } from '../components/toast.js';
import { timeEl } from '../components/time.js';
import { notify, state } from '../state.js';

/** @typedef {import('../types.js').Topic} Topic */
/** @typedef {import('../types.js').Project} Project */
/** @typedef {typeof import('../state.js').state} State */

export const name = 'settings';
export const title = 'Settings';
export const subtitle = 'Project policy, timing and members';
/** @type {Topic[]} */
export const topics = ['status', 'me'];

/**
 * Numeric settings; bounds mirror the server's validation (server/settings.py LIMITS).
 * @type {{key: string, label: string, unit: string, min: number, max: number, hint: string}[]}
 */
const KNOBS = [
  { key: 'recent_edit_minutes', label: 'Recent-edit window', unit: 'minutes', min: 1, max: 1440, hint: 'How long an edit counts as "recent" for conflict checks.' },
  { key: 'auto_claim_minutes', label: 'Auto-claim lease', unit: 'minutes', min: 1, max: 1440, hint: 'Soft lease taken automatically on every edited file.' },
  { key: 'intent_claim_hours', label: 'Intent claim lease', unit: 'hours', min: 1, max: 168, hint: 'Lease for claims taken when declaring an intent.' },
  { key: 'session_idle_minutes', label: 'Idle after', unit: 'minutes', min: 1, max: 1440, hint: 'A silent session is shown as idle after this long.' },
  { key: 'session_expire_minutes', label: 'Expire after', unit: 'minutes', min: 5, max: 10080, hint: 'A silent session ends and releases its claims.' },
  { key: 'notification_dedupe_minutes', label: 'Notification dedupe', unit: 'minutes', min: 0, max: 1440, hint: 'Suppress repeated identical alerts within this window.' },
];

export function mount() {
  fill($('#knobs'), KNOBS.map((k) => h('div', { class: 'field knob' },
    h('label', { for: `k-${k.key}` }, k.label),
    h('div', { class: 'unit-input' },
      h('input', { id: `k-${k.key}`, name: k.key, type: 'number', min: k.min, max: k.max, step: 'any', required: true }),
      h('span', null, k.unit)),
    h('span', { class: 'hint' }, `${k.hint} (${k.min}–${k.max})`))));
  const form = $('#settings-form');
  form.addEventListener('submit', submit);
  form.addEventListener('input', () => { state.ui.settingsDirty = true; });
  $('#settings-reset').addEventListener('click', () => {
    state.ui.settingsDirty = false;
    showError($('#settings-error'));
    notify('me');
  });
}

/** @param {State} s */
export function render(s) {
  if (!s.status || !s.me) return;
  const me = s.me.member;
  const isAdmin = me.role === 'admin';
  const project = s.status.project;
  const settings = /** @type {Record<string, any>} */ (project.settings || {});
  const form = $('#settings-form');
  $('#settings-note').hidden = isAdmin;
  if (!s.ui.settingsDirty) {
    for (const r of $$('input[name="policy"]', form)) r.checked = r.value === settings.policy;
    for (const k of KNOBS) $(`#k-${k.key}`).value = settings[k.key] != null ? String(settings[k.key]) : '';
  }
  for (const el of $$('input, button', form)) el.disabled = !isAdmin;

  /** @type {Record<string, number>} */
  const live = {};
  for (const x of s.status.sessions) live[x.member_id] = (live[x.member_id] || 0) + 1;
  $('#members-count').textContent = String(s.status.members.length);
  fill($('#members'), s.status.members.map((m) => h('li', { class: 'member' },
    avatar(m.name, 'lg'),
    h('div', { class: 'grow' },
      h('strong', null, m.name, me.id === m.id ? h('span', { class: 'muted' }, ' (you)') : null),
      h('span', { class: 'muted small' }, 'joined ', timeEl(m.created_at))),
    live[m.id] ? h('span', { class: 'agent-state' }, h('span', { class: 'dot active' }), plural(live[m.id], 'session')) : null,
    m.role === 'admin' ? badge('admin', 'admin') : badge('member', ''))));

  fill($('#project-info'),
    h('dt', null, 'Name'), h('dd', null, project.name),
    h('dt', null, 'Project id'), h('dd', null, h('code', null, project.id),
      h('button', { type: 'button', class: 'btn btn-ghost btn-icon btn-sm', 'aria-label': 'Copy project id', title: 'Copy', onclick: () => copyText(project.id) }, icon('copy'))),
    h('dt', null, 'Created'), h('dd', null, timeEl(project.created_at)),
    h('dt', null, 'Policy'), h('dd', null, badge(settings.policy || '—', settings.policy === 'strict' ? 'block' : 'active')),
    h('dt', null, 'Signed in as'), h('dd', null, person(me.name), badge(me.role, me.role === 'admin' ? 'admin' : '')));
}

/** @param {string} t */
function copyText(t) {
  if (!navigator.clipboard || !navigator.clipboard.writeText) return;
  navigator.clipboard.writeText(t).then(() => toast('ok', 'Copied to clipboard'), () => toast('error', 'Copy failed'));
}

/** @param {SubmitEvent} ev */
async function submit(ev) {
  ev.preventDefault();
  const err = $('#settings-error');
  showError(err);
  const form = $('#settings-form');
  /** @type {Record<string, string | number>} */
  const body = {};
  const pol = $('input[name="policy"]:checked', form);
  if (pol) body.policy = pol.value;
  for (const k of KNOBS) {
    const input = $(`#k-${k.key}`);
    const raw = input.value.trim();
    const v = Number(raw);
    if (raw === '' || !Number.isFinite(v) || v < k.min || v > k.max) {
      showError(err, `${k.label} must be a number between ${k.min} and ${k.max}.`);
      input.focus();
      return;
    }
    body[k.key] = v;
  }
  const btn = $('#settings-save');
  btn.disabled = true;
  try {
    const project = /** @type {Project} */ (await api('PATCH', '/settings', body));
    state.ui.settingsDirty = false;
    if (state.status) state.status.project = project;
    toast('ok', 'Settings saved', `Policy: ${project.settings.policy}`);
    notify('status');
  } catch (e) {
    if (e instanceof ApiError && e.status) showError(err, e.detail);
  } finally {
    btn.disabled = false;
  }
}
