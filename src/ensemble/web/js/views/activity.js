// Activity: the live event feed with category filters and pause/resume. Live events are prepended one by one
// (so screen readers announce only the new item); filter changes and resyncs rebuild the list.

import { $, fill, h } from '../dom.js';
import { emptyItem } from '../components/empty.js';
import { setIcon, icon } from '../components/icons.js';
import { timeEl } from '../components/time.js';
import { CATEGORIES, categoryOf, describe } from '../events.js';
import { notify, state } from '../state.js';
import { onLiveEvent } from '../sync.js';

/** @typedef {import('../types.js').Topic} Topic */
/** @typedef {import('../types.js').EventRecord} EventRecord */
/** @typedef {typeof import('../state.js').state} State */

export const name = 'activity';
export const title = 'Activity';
export const subtitle = 'Everything that happens across the team, live';
/** @type {Topic[]} */
export const topics = ['events', 'feed'];

const RENDER_LIMIT = 300;

export function mount() {
  state.feed.filters = new Set(CATEGORIES.map((c) => c.key));
  $('#feed-pause').addEventListener('click', () => setPaused(!state.feed.paused));
  $('#feed-new').addEventListener('click', () => setPaused(false));
  onLiveEvent(append);
}

/**
 * @param {State} s
 * @param {Set<Topic>} changed
 */
export function render(s, changed) {
  renderFilters(s);
  if (changed.has('feed')) rebuild(s);
}

/**
 * @param {EventRecord} ev
 * @param {boolean} fresh highlight briefly (just arrived)
 */
function feedItem(ev, fresh) {
  const cat = categoryOf(ev.type);
  const { main, sub } = describe(ev);
  return h('li', { class: `feed-item${fresh ? ' fresh' : ''}`, dataset: { id: String(ev.id) } },
    h('span', { class: 'feed-icon', dataset: { cat } }, icon(cat)),
    h('div', null, h('div', { class: 'feed-text' }, main), sub.length ? h('div', { class: 'feed-sub' }, sub.map((x) => h('div', null, x))) : null),
    h('span', { class: 'feed-time' }, timeEl(ev.created_at)));
}

/**
 * @param {string} key
 */
function toggleFilter(key) {
  if (state.feed.filters.has(key)) state.feed.filters.delete(key);
  else state.feed.filters.add(key);
  notify('feed');
}

function toggleAll() {
  if (state.feed.filters.size === CATEGORIES.length) state.feed.filters.clear();
  else for (const c of CATEGORIES) state.feed.filters.add(c.key);
  notify('feed');
}

/** @param {State} s */
function renderFilters(s) {
  /** @type {Record<string, number>} */
  const counts = {};
  for (const e of s.events) {
    const c = categoryOf(e.type);
    counts[c] = (counts[c] || 0) + 1;
  }
  fill($('#feed-filters'),
    h('button', { type: 'button', class: 'filter-chip', 'aria-pressed': String(s.feed.filters.size === CATEGORIES.length), onclick: toggleAll }, 'All'),
    CATEGORIES.map(({ key, label }) => h('button', {
      type: 'button', class: 'filter-chip', 'aria-pressed': String(s.feed.filters.has(key)), onclick: () => toggleFilter(key),
    }, label, h('span', { class: 'n' }, String(counts[key] || 0)))));
  renderControls(s);
}

/** @param {State} s */
function rebuild(s) {
  const box = $('#feed');
  const list = s.events.filter((e) => s.feed.filters.has(categoryOf(e.type))).slice(-RENDER_LIMIT).reverse();
  box.setAttribute('aria-live', 'off'); // don't re-announce the whole list
  if (!list.length) fill(box, emptyItem(s.events.length ? 'No events match these filters' : 'No activity yet'));
  else fill(box, list.map((e) => feedItem(e, false)));
  setTimeout(() => box.setAttribute('aria-live', 'polite'), 50);
  s.feed.pending = 0;
  renderControls(s);
}

/**
 * A live event arrived: prepend it, or count it while paused.
 * @param {EventRecord} ev
 */
function append(ev) {
  const visible = state.feed.filters.has(categoryOf(ev.type));
  if (state.feed.paused) {
    if (visible) state.feed.pending += 1;
    return; // the 'events' notification re-renders the controls
  }
  if (!visible) return;
  const box = $('#feed');
  if (box.querySelector('.empty')) box.replaceChildren();
  box.prepend(feedItem(ev, true));
  while (box.children.length > RENDER_LIMIT) box.lastElementChild.remove();
}

/** @param {State} s */
function renderControls(s) {
  const btn = $('#feed-pause');
  btn.setAttribute('aria-pressed', String(s.feed.paused));
  setIcon($('[data-icon]', btn), s.feed.paused ? 'play' : 'pause');
  $('.lbl', btn).textContent = s.feed.paused ? 'Resume' : 'Pause';
  const nb = $('#feed-new');
  nb.hidden = !s.feed.pending;
  nb.textContent = `${s.feed.pending} new ${s.feed.pending === 1 ? 'event' : 'events'} — show`;
}

/** @param {boolean} paused */
function setPaused(paused) {
  state.feed.paused = paused;
  if (!paused) {
    state.feed.seenId = state.lastEventId;
    notify('feed');
  } else {
    renderControls(state);
  }
}
