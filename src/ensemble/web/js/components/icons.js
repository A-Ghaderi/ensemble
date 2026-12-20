// The dashboard's icon set (24×24, stroke-only), built with createElementNS from plain data: no markup strings.

const SVGNS = 'http://www.w3.org/2000/svg';

/**
 * Each icon is a list of shapes: a string is a <path d>, a pair is [tag, attributes].
 * @type {Record<string, (string | [string, Record<string, string>])[]>}
 */
const ICONS = {
  overview: [['rect', { x: '3', y: '3', width: '7', height: '9', rx: '1.5' }], ['rect', { x: '14', y: '3', width: '7', height: '5', rx: '1.5' }], ['rect', { x: '14', y: '12', width: '7', height: '9', rx: '1.5' }], ['rect', { x: '3', y: '16', width: '7', height: '5', rx: '1.5' }]],
  files: ['M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z', 'M14 3v5h5'],
  activity: ['M3 12h4l3-8 4 16 3-8h4'],
  decisions: ['M5 4.5A1.5 1.5 0 0 1 6.5 3H19v15H6.5A1.5 1.5 0 0 0 5 19.5z', 'M5 19.5A1.5 1.5 0 0 0 6.5 21H19v-3', 'M9 8h6M9 11.5h4'],
  messages: ['M4 5h16v11H9l-5 4z'],
  settings: ['M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0', ['circle', { cx: '16', cy: '6', r: '2' }], ['circle', { cx: '10', cy: '12', r: '2' }], ['circle', { cx: '18', cy: '18', r: '2' }]],
  theme: [['circle', { cx: '12', cy: '12', r: '4' }], 'M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4'],
  moon: ['M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z'],
  logout: ['M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3', 'M10 17l-5-5 5-5M5 12h11'],
  search: [['circle', { cx: '11', cy: '11', r: '6.5' }], 'M20 20l-4.2-4.2'],
  pause: ['M9 5v14M15 5v14'],
  play: ['M7 5l12 7-12 7z'],
  lock: [['rect', { x: '5', y: '11', width: '14', height: '9', rx: '2' }], 'M8 11V8a4 4 0 0 1 8 0v3'],
  branch: [['circle', { cx: '6', cy: '5', r: '2' }], ['circle', { cx: '6', cy: '19', r: '2' }], ['circle', { cx: '18', cy: '7', r: '2' }], 'M6 7v10M18 9c0 5-6 4-11 8'],
  alert: ['M12 3l9.5 17h-19z', 'M12 10v4M12 17.5v.01'],
  edit: ['M4 20h4L19 9l-4-4L4 16z', 'M13.5 6.5l4 4'],
  session: [['rect', { x: '3', y: '4', width: '18', height: '14', rx: '2' }], 'M7 9l3 3-3 3M12 15h5'],
  intent: [['circle', { cx: '12', cy: '12', r: '8' }], ['circle', { cx: '12', cy: '12', r: '3.5' }]],
  claim: ['M4 12V5a1 1 0 0 1 1-1h7l8 8-8 8z', ['circle', { cx: '8.5', cy: '8.5', r: '1.2' }]],
  conflict: ['M12 3l9.5 17h-19z', 'M12 10v4M12 17.5v.01'],
  message: ['M4 5h16v11H9l-5 4z'],
  decision: ['M5 13l4 4L19 7'],
  project: ['M3 7l9-4 9 4-9 4z', 'M3 12l9 4 9-4M3 17l9 4 9-4'],
  bell: ['M6 16V11a6 6 0 0 1 12 0v5l2 2H4z', 'M10 21h4'],
  copy: [['rect', { x: '8', y: '8', width: '12', height: '12', rx: '2' }], 'M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3'],
  x: ['M6 6l12 12M18 6L6 18'],
};

/**
 * A decorative (aria-hidden) SVG icon. Unknown names render an empty icon.
 * @param {string} name
 * @param {string} [cls]
 * @returns {SVGSVGElement}
 */
export function icon(name, cls = 'icon') {
  const svg = document.createElementNS(SVGNS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('class', cls);
  svg.setAttribute('aria-hidden', 'true');
  for (const shape of ICONS[name] || []) {
    const [tag, attrs] = typeof shape === 'string' ? ['path', { d: shape }] : shape;
    const el = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    svg.appendChild(el);
  }
  return svg;
}

/**
 * Fill every empty `<span data-icon="name">` placeholder in static markup.
 * @param {ParentNode} [root]
 */
export function hydrateIcons(root = document) {
  for (const el of root.querySelectorAll('[data-icon]')) {
    if (!el.firstChild) el.appendChild(icon(/** @type {HTMLElement} */ (el).dataset.icon || ''));
  }
}

/**
 * Swap the icon inside a `[data-icon]` slot.
 * @param {Element} slot
 * @param {string} name
 */
export function setIcon(slot, name) {
  slot.replaceChildren(icon(name));
}
