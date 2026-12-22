// Tiny DOM toolkit. Security rule for the whole dashboard: untrusted text only ever reaches the page as
// text nodes or attribute values set through h(); nothing assigns innerHTML/outerHTML.

/**
 * @typedef {Node | string | number | null | undefined | false | Child[]} Child
 * Anything h() accepts as a child: nodes, text (rendered as a text node), nested arrays; falsy values and
 * empty strings are skipped.
 */

/** @type {(sel: string, root?: ParentNode) => any} */
export const $ = (sel, root = document) => root.querySelector(sel);

/** @type {(sel: string, root?: ParentNode) => any[]} */
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/**
 * Create an element.
 * Attributes: `class`, `dataset` (object), `onX` (event listener function), `true` (boolean attribute);
 * `null`/`false` values are skipped, everything else is set as a string attribute.
 * @param {string} tag
 * @param {Record<string, any> | null} [attrs]
 * @param {...Child} children
 * @returns {HTMLElement}
 */
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      // through the CSSOM: the Content-Security-Policy forbids style attributes, not this
      else if (k === 'style') el.style.cssText = String(v);
      else if (k === 'dataset') Object.assign(el.dataset, v);
      else if (k.startsWith('on')) {
        // Never turn data into an inline handler attribute.
        if (typeof v !== 'function') throw new TypeError(`h(): ${k} must be a function`);
        el.addEventListener(k.slice(2), v);
      } else if (v === true) el.setAttribute(k, '');
      else el.setAttribute(k, String(v));
    }
  }
  append(el, children);
  return el;
}

/**
 * @param {Node} el
 * @param {Child[]} kids
 */
function append(el, kids) {
  for (const c of kids) {
    if (c == null || c === false || c === '') continue;
    if (Array.isArray(c)) append(el, c);
    else if (c instanceof Node) el.appendChild(c);
    else el.appendChild(document.createTextNode(String(c)));
  }
}

/**
 * Replace all children of `el`.
 * @template {Element} E
 * @param {E} el
 * @param {...Child} kids
 * @returns {E}
 */
export function fill(el, ...kids) {
  el.replaceChildren();
  append(el, kids);
  return el;
}

/**
 * Server-generated text uses `backticks` around paths and symbols; render those spans as <code>.
 * An unmatched trailing backtick is kept literally.
 * @param {string | null | undefined} text
 * @returns {Child}
 */
export function inlineCode(text) {
  const s = String(text == null ? '' : text);
  const parts = s.split('`');
  if (parts.length < 3) return s;
  return parts.map((t, i) => (i % 2 === 0 ? t : i < parts.length - 1 ? h('code', null, t) : '`' + t));
}

/**
 * Show a message in a form's error slot (or hide it with an empty message).
 * @param {HTMLElement} el
 * @param {string} [message]
 */
export function showError(el, message) {
  el.textContent = message || '';
  el.hidden = !message;
}
