// Small inline tokens: status badges, path chips (clickable to look the file up), tag pills, capped chip lists.

import { h } from '../dom.js';
import { isGlob } from '../format.js';
import { openLookup } from '../router.js';
import { icon } from './icons.js';

/** @typedef {import('../dom.js').Child} Child */

/**
 * A status/severity badge; `cls` picks the colour (e.g. "active", "exclusive", "high", "admin").
 * @param {string} text
 * @param {string} [cls]
 */
export function badge(text, cls) {
  return h('span', { class: `badge ${cls || ''}`.trim() }, text);
}

/**
 * A monospace path chip. Single paths are buttons that open the file lookup; globs are plain text.
 * @param {string} p
 * @param {{lock?: boolean, cls?: string}} [opts]
 */
export function pathChip(p, opts = {}) {
  const kids = [opts.lock ? icon('lock') : null, p];
  if (!isGlob(p)) {
    return h('button', { type: 'button', class: `chip ${opts.cls || ''}`, title: `Look up ${p}`, onclick: () => openLookup(p) }, kids);
  }
  return h('span', { class: `chip ${opts.cls || ''}`, title: p }, kids);
}

/**
 * A path rendered as link-styled text that opens the file lookup.
 * @param {string} p
 */
export function pathLink(p) {
  return h('button', { type: 'button', class: 'path linkish', title: `Look up ${p}`, onclick: () => openLookup(p) }, p);
}

/** @param {string} t */
export const tagChip = (t) => h('span', { class: 'chip pill' }, t);

/** @param {string} s */
export const symbolChip = (s) => h('span', { class: 'chip sym' }, s);

/**
 * Render the first `max` items as chips and summarise the rest as "+N" (full list in the tooltip).
 * @param {string[]} items
 * @param {number} max
 * @param {(item: string) => Child} render
 */
export function chipList(items, max, render) {
  const shown = items.slice(0, max).map(render);
  if (items.length > max) shown.push(h('span', { class: 'chip', title: items.slice(max).join(', ') }, `+${items.length - max}`));
  return h('div', { class: 'chips' }, shown);
}
