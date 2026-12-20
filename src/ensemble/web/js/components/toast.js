// Transient notifications in the bottom-right corner. At most four are shown; hovering pauses dismissal.

import { $, h, inlineCode } from '../dom.js';
import { icon } from './icons.js';

const MAX_VISIBLE = 4;

/** @typedef {'ok' | 'error' | 'block' | 'high' | 'message' | 'info'} ToastKind */

/** @param {string} kind */
function glyphFor(kind) {
  if (kind === 'block' || kind === 'high' || kind === 'error') return 'alert';
  if (kind === 'message') return 'message';
  if (kind === 'ok') return 'decision';
  return 'bell';
}

/**
 * Show a toast. `body` may contain `backticks` (rendered as code); it is always inserted as text.
 * Errors and blocks are announced assertively (role=alert), everything else politely (role=status).
 * @param {ToastKind | string} kind
 * @param {string} title
 * @param {string} [body]
 * @param {number} [timeout] ms
 */
export function toast(kind, title, body, timeout = 6000) {
  const box = $('#toasts');
  while (box.children.length >= MAX_VISIBLE) box.firstElementChild.remove();
  /** @type {ReturnType<typeof setTimeout> | undefined} */
  let timer;
  const dismiss = () => {
    clearTimeout(timer);
    el.classList.add('leaving');
    setTimeout(() => el.remove(), 180);
  };
  const el = h('div', { class: 'toast', dataset: { kind }, role: kind === 'block' || kind === 'error' ? 'alert' : 'status' },
    icon(glyphFor(kind)),
    h('div', null, h('div', { class: 'toast-title' }, title), body ? h('div', { class: 'toast-body' }, inlineCode(body)) : null),
    h('button', { type: 'button', class: 'btn btn-ghost btn-icon btn-sm', 'aria-label': 'Dismiss notification', onclick: dismiss }, icon('x')));
  el.addEventListener('mouseenter', () => clearTimeout(timer));
  el.addEventListener('mouseleave', () => { timer = setTimeout(dismiss, 2500); });
  box.appendChild(el);
  timer = setTimeout(dismiss, timeout);
}
