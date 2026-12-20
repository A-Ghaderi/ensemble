// Decisions: the team's living spec (searchable, supersede/reinstate) and the form to record a new one.

import { api, ApiError } from '../api.js';
import { $, fill, h, showError } from '../dom.js';
import { matches } from '../format.js';
import { person } from '../components/avatar.js';
import { badge, tagChip } from '../components/chips.js';
import { emptyItem } from '../components/empty.js';
import { toast } from '../components/toast.js';
import { timeEl } from '../components/time.js';
import { notify, state } from '../state.js';
import { refreshDecisions } from '../sync.js';

/** @typedef {import('../types.js').Topic} Topic */
/** @typedef {import('../types.js').Decision} Decision */
/** @typedef {import('../types.js').DecisionStatus} DecisionStatus */
/** @typedef {typeof import('../state.js').state} State */

export const name = 'decisions';
export const title = 'Decisions';
export const subtitle = "The team's living spec, injected into every agent";
/** @type {Topic[]} */
export const topics = ['decisions', 'ui'];

const MAX_TAGS = 10;

export function mount() {
  $('#dec-form').addEventListener('submit', submit);
  $('#dec-filter').addEventListener('input', (/** @type {InputEvent} */ e) => {
    state.ui.decQuery = /** @type {HTMLInputElement} */ (e.target).value;
    notify('ui');
  });
  $('#dec-superseded').addEventListener('change', (/** @type {Event} */ e) => {
    state.ui.showSuperseded = /** @type {HTMLInputElement} */ (e.target).checked;
    notify('ui');
  });
}

/** @param {State} s */
export function render(s) {
  if (!s.decisions) return;
  const box = $('#decisions');
  const q = s.ui.decQuery.trim().toLowerCase();
  let list = s.decisions.filter((d) => s.ui.showSuperseded || d.status === 'active');
  if (q) list = list.filter((d) => matches([d.title, d.body, d.member_name, ...(d.tags || [])], q));
  $('#dec-count').textContent = `${s.decisions.filter((d) => d.status === 'active').length} active`;
  if (!list.length) {
    fill(box, emptyItem(q ? 'No decisions match' : 'No decisions yet',
      q ? null : 'Record the conventions every agent must follow — they are injected at session start.'));
    return;
  }
  fill(box, list.map(decisionItem));
}

/** @param {Decision} d */
function decisionItem(d) {
  const active = d.status === 'active';
  return h('li', { class: `decision ${d.status}` },
    h('div', { class: 'decision-top' },
      h('h3', { class: 'decision-title' }, d.title),
      active ? null : badge('superseded', 'superseded'),
      h('button', {
        type: 'button', class: `btn btn-sm ${active ? 'btn-ghost' : ''}`,
        'aria-label': `${active ? 'Supersede' : 'Reinstate'} decision: ${d.title}`,
        onclick: (/** @type {MouseEvent} */ e) => setStatus(d, active ? 'superseded' : 'active', /** @type {HTMLButtonElement} */ (e.currentTarget)),
      }, active ? 'Supersede' : 'Reinstate')),
    d.body ? h('p', { class: 'decision-body' }, d.body) : null,
    h('div', { class: 'decision-foot' },
      person(d.member_name), timeEl(d.created_at),
      (d.tags || []).length ? h('div', { class: 'chips' }, d.tags.map(tagChip)) : null));
}

/**
 * @param {Decision} d
 * @param {DecisionStatus} status
 * @param {HTMLButtonElement} btn
 */
async function setStatus(d, status, btn) {
  if (status === 'superseded' && !window.confirm(`Mark "${d.title}" as superseded? Agents will stop receiving it.`)) return;
  btn.disabled = true;
  try {
    await api('PATCH', `/decisions/${encodeURIComponent(d.id)}`, { status });
    await refreshDecisions();
    toast('ok', status === 'superseded' ? 'Decision superseded' : 'Decision reinstated', d.title);
  } catch (e) {
    btn.disabled = false;
    if (e instanceof ApiError && e.status) toast('error', 'Could not update decision', e.detail);
  }
}

/** @param {SubmitEvent} ev */
async function submit(ev) {
  ev.preventDefault();
  const form = /** @type {HTMLFormElement} */ (ev.target);
  const err = $('#dec-error');
  showError(err);
  const title = $('#dec-title').value.trim();
  const body = $('#dec-body').value.trim();
  const tags = $('#dec-tags').value.split(',').map((/** @type {string} */ t) => t.trim()).filter(Boolean).slice(0, MAX_TAGS);
  if (!title) {
    showError(err, 'A title is required.');
    $('#dec-title').focus();
    return;
  }
  const btn = $('button[type="submit"]', form);
  btn.disabled = true;
  try {
    await api('POST', '/decisions', { title, body, tags });
    form.reset();
    toast('ok', 'Decision recorded', title);
    await refreshDecisions();
  } catch (e) {
    if (e instanceof ApiError && e.status) showError(err, e.detail);
  } finally {
    btn.disabled = false;
  }
}
