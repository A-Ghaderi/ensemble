// Empty-state placeholder for lists and panels with nothing to show.

import { h } from '../dom.js';

/**
 * @param {string} title
 * @param {string | null} [hint]
 */
export function emptyState(title, hint) {
  return h('div', { class: 'empty' }, h('strong', null, title), hint || null);
}

/**
 * An empty state wrapped in a list item, for <ol>/<ul> containers.
 * @param {string} title
 * @param {string | null} [hint]
 */
export function emptyItem(title, hint) {
  return h('li', null, emptyState(title, hint));
}
