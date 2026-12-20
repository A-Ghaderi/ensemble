// Self-updating time displays: relative timestamps (<time data-ts>) and lease countdowns ([data-exp]).
// refreshTimes()/refreshCountdowns() re-render every instance on the page; main.js calls them on timers.

import { $$, h } from '../dom.js';
import { countdownText, localDateTime, relTime } from '../format.js';
import { serverNow } from '../clock.js';

/**
 * "5m ago", with the exact time as tooltip and machine-readable datetime.
 * @param {number | null | undefined} ts unix seconds
 */
export function timeEl(ts) {
  return h('time', {
    datetime: ts ? new Date(ts * 1000).toISOString() : '',
    title: ts ? localDateTime(ts) : null,
    dataset: { ts: String(ts || '') },
  }, relTime(ts));
}

/**
 * Live countdown to `exp`; turns orange in the last 5 minutes and struck-through once expired.
 * @param {number} exp unix seconds
 */
export function countdownEl(exp) {
  const el = h('span', { class: 'countdown', dataset: { exp: String(exp) }, title: localDateTime(exp) });
  updateCountdown(el);
  return el;
}

/** @param {HTMLElement} el */
function updateCountdown(el) {
  const exp = Number(el.dataset.exp);
  const d = exp - serverNow();
  el.textContent = countdownText(exp);
  el.classList.toggle('soon', d > 0 && d < 300);
  el.classList.toggle('expired', d <= 0);
}

/** Re-render every relative timestamp on the page. */
export function refreshTimes() {
  for (const el of $$('time[data-ts]')) {
    const ts = Number(el.dataset.ts);
    if (ts) el.textContent = relTime(ts);
  }
}

/**
 * Re-render every countdown on the page.
 * @returns {boolean} whether any lease expired since the last refresh
 */
export function refreshCountdowns() {
  let expired = false;
  for (const el of $$('[data-exp]')) {
    const was = el.classList.contains('expired');
    updateCountdown(el);
    if (!was && el.classList.contains('expired')) expired = true;
  }
  return expired;
}
