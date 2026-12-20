// Dark/light theme. index.html applies the stored theme before first paint; this module owns toggling it and
// keeping every theme toggle's icon and label in sync.

import { $, $$ } from './dom.js';
import { setIcon } from './components/icons.js';

const KEY_THEME = 'ensemble.theme';

/** @typedef {'dark' | 'light'} Theme */

/** @returns {Theme} */
export function currentTheme() {
  return document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
}

/**
 * @param {Theme} theme
 * @param {boolean} [persist] remember the choice in localStorage
 */
export function setTheme(theme, persist = true) {
  document.documentElement.setAttribute('data-theme', theme);
  if (persist) {
    try {
      localStorage.setItem(KEY_THEME, theme);
    } catch {
      // storage disabled: the choice lasts for this page only
    }
  }
  const label = theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme';
  for (const b of $$('.theme-toggle')) {
    b.setAttribute('aria-label', label);
    b.title = label;
    const slot = $('[data-icon]', b);
    if (slot) setIcon(slot, theme === 'dark' ? 'theme' : 'moon');
  }
}

/** Sync the toggles with the pre-paint theme and make them clickable. */
export function mountThemeToggles() {
  setTheme(currentTheme(), false);
  for (const b of $$('.theme-toggle')) b.addEventListener('click', () => setTheme(currentTheme() === 'dark' ? 'light' : 'dark'));
}
