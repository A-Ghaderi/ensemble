// Pure text formatting for people: relative times, countdowns, plurals, names. No DOM.

import { serverNow } from './clock.js';

const AGENT_LABEL = { 'claude-code': 'Claude Code', codex: 'Codex', cursor: 'Cursor', gemini: 'Gemini CLI', aider: 'Aider', mcp: 'MCP', cli: 'CLI', other: 'Agent' };

/**
 * "just now", "5m ago", "3d ago", or a date for anything older than 30 days.
 * @param {number | null | undefined} ts unix seconds
 */
export function relTime(ts) {
  if (!ts) return '—';
  const d = Math.max(0, serverNow() - ts);
  if (d < 10) return 'just now';
  if (d < 60) return `${Math.floor(d)}s ago`;
  if (d < 3600) return `${Math.floor(d / 60)}m ago`;
  if (d < 86400) return `${Math.floor(d / 3600)}h ago`;
  if (d < 86400 * 30) return `${Math.floor(d / 86400)}d ago`;
  return new Date(ts * 1000).toLocaleDateString();
}

/**
 * Time left until `exp`: "4m 05s", "2h 10m", "3d 1h" or "expired".
 * @param {number} exp unix seconds
 */
export function countdownText(exp) {
  const d = exp - serverNow();
  if (d <= 0) return 'expired';
  if (d < 3600) return `${Math.floor(d / 60)}m ${String(Math.floor(d % 60)).padStart(2, '0')}s`;
  if (d < 86400) return `${Math.floor(d / 3600)}h ${Math.floor((d % 3600) / 60)}m`;
  return `${Math.floor(d / 86400)}d ${Math.floor((d % 86400) / 3600)}h`;
}

/** @param {number} ts unix seconds */
export const localDateTime = (ts) => new Date(ts * 1000).toLocaleString();

/**
 * "1 claim", "3 claims", "2 people".
 * @param {number} n
 * @param {string} one
 * @param {string} [many]
 */
export function plural(n, one, many) {
  return `${n} ${n === 1 ? one : many || one + 's'}`;
}

/**
 * Up to two upper-case initials: "sara" → "SA", "mike.lee" → "ML".
 * @param {string | null | undefined} name
 */
export function initials(name) {
  const parts = String(name || '?').split(/[\s._-]+/).filter(Boolean);
  const raw = parts.length > 1
    ? Array.from(parts[0])[0] + Array.from(parts[1])[0]
    : Array.from(parts[0] || '?').slice(0, 2).join('');
  return raw.toUpperCase();
}

/**
 * Stable 32-bit FNV-1a hash, used to give each person a consistent colour.
 * @param {string} s
 */
export function hashStr(s) {
  let x = 2166136261;
  for (const ch of String(s)) {
    x ^= /** @type {number} */ (ch.codePointAt(0));
    x = Math.imul(x, 16777619);
  }
  return x >>> 0;
}

/** @param {string | null | undefined} agent */
export function agentLabel(agent) {
  return AGENT_LABEL[/** @type {keyof AGENT_LABEL} */ (agent)] || agent || 'agent';
}

/**
 * Whether a claim pattern covers several files (so it can't be looked up as one path).
 * @param {string} p
 */
export function isGlob(p) {
  return /[*?[\]{}]/.test(p) || p.endsWith('/');
}

/**
 * Case-insensitive "any of these values contains the query".
 * @param {unknown[]} values
 * @param {string} q lower-cased query
 */
export function matches(values, q) {
  return values.some((v) => v && String(v).toLowerCase().includes(q));
}
