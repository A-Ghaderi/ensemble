// People: a coloured initials avatar (colour stable per name) and the avatar + name pair.

import { h } from '../dom.js';
import { hashStr, initials } from '../format.js';

const PALETTE = ['#4f46e5', '#0e7490', '#047857', '#b45309', '#be123c', '#7c3aed', '#1d4ed8', '#a21caf', '#c2410c', '#0f766e', '#4d7c0f', '#9f1239'];

/**
 * Decorative avatar (the name is always shown or announced next to it).
 * @param {string | null | undefined} name
 * @param {'' | 'sm' | 'lg'} [size]
 */
export function avatar(name, size = '') {
  return h('span', {
    class: `avatar ${size}`.trim(),
    style: `--av:${PALETTE[hashStr(String(name || '').toLowerCase()) % PALETTE.length]}`,
    title: name || '',
    'aria-hidden': 'true',
  }, initials(name));
}

/**
 * Avatar followed by the name.
 * @param {string | null | undefined} name
 * @param {'' | 'sm' | 'lg'} [size]
 */
export function person(name, size = 'sm') {
  return h('span', { class: 'person' }, avatar(name, size), h('span', { class: 'person-name' }, name || 'unknown'));
}
