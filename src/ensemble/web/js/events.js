// Everything the dashboard knows about each event type, in one table: its feed category, how to say it as a
// sentence, what server data it invalidates, and whether it deserves a toast. Adding an event type means adding
// one entry to EVENTS; the SSE subscription list, filters and refresh logic are all derived from it.

import { serverNow } from './clock.js';
import { h, inlineCode } from './dom.js';
import { agentLabel, plural } from './format.js';
import { badge, chipList, pathChip, tagChip } from './components/chips.js';

/** @typedef {import('./types.js').EventRecord} EventRecord */
/** @typedef {import('./types.js').Severity} Severity */
/** @typedef {import('./types.js').Conflict} Conflict */
/** @typedef {import('./dom.js').Child} Child */
/** @typedef {'status' | 'notifications' | 'decisions' | 'me'} Resource */
/** @typedef {{kind: string, title: string, body: string, timeout: number}} ToastSpec */
/** @typedef {{main: Child[], sub: Child[]}} Sentence */

/**
 * @typedef {object} EventSpec
 * @property {string} cat                        feed category (see CATEGORIES); also the icon name
 * @property {Resource[]} refresh               server data to reload when this event arrives live
 * @property {(ev: EventRecord, p: Record<string, any>) => Sentence} describe
 * @property {(ev: EventRecord, p: Record<string, any>, me: string) => ToastSpec | null} [toast]
 */

/** Feed filter categories, in display order. */
export const CATEGORIES = [
  { key: 'session', label: 'Sessions' }, { key: 'intent', label: 'Intents' }, { key: 'claim', label: 'Claims' },
  { key: 'edit', label: 'Edits' }, { key: 'conflict', label: 'Conflicts' }, { key: 'message', label: 'Messages' },
  { key: 'decision', label: 'Decisions' }, { key: 'project', label: 'Project' },
];

const SEV_RANK = { info: 0, low: 1, medium: 2, high: 3, block: 4 };

/** @param {string} sev */
export const severityRank = (sev) => SEV_RANK[/** @type {Severity} */ (sev)] ?? 0;

/**
 * Severity shown for a conflict event: "block" for blocked edits, otherwise the worst conflict (at least medium).
 * @param {EventRecord} ev
 * @returns {Severity}
 */
export function conflictSeverity(ev) {
  if (ev.type === 'conflict.blocked') return 'block';
  let best = 'info';
  for (const c of (ev.payload || {}).conflicts || []) if (severityRank(c.severity) > severityRank(best)) best = c.severity;
  return /** @type {Severity} */ (best === 'info' ? 'medium' : best);
}

/**
 * Conflict events (warned or blocked) from the last `seconds`.
 * @param {EventRecord[]} events
 * @param {number} seconds
 */
export function recentConflicts(events, seconds) {
  const since = serverNow() - seconds;
  return events.filter((e) => e.type.startsWith('conflict.') && e.created_at >= since);
}

// ------------------------------------------------------------------ sentence fragments

/** @param {EventRecord} ev */
const who = (ev) => h('strong', null, ev.actor || 'System');
/** @param {EventRecord} ev */
const agentOf = (ev) => [h('strong', null, ev.actor || 'An agent'), "'s agent"];
/** @param {string} t */
const code = (t) => h('code', null, t);
/** @param {string} t */
const quote = (t) => h('span', { class: 'quote' }, `“${t}”`);
/** @param {string[] | undefined} list */
const syms = (list) => (list && list.length
  ? [' (', h('span', { class: 'sym' }, list.slice(0, 4).join(', ') + (list.length > 4 ? '…' : '')), ')'] : null);
/** @param {number} a @param {number} r */
const lines = (a, r) => [' ', h('span', { class: 'plus' }, `+${a || 0}`), ' ', h('span', { class: 'minus' }, `−${r || 0}`)];
/** @param {string | undefined} note */
const handoff = (note) => (note ? [h('div', { class: 'handoff' }, 'Handoff: ', note)] : []);
/** @param {string | undefined} branch */
const onBranch = (branch) => (branch ? [' on ', code(branch)] : null);

const STATUS = /** @type {Resource[]} */ (['status']);
const STATUS_NOTIF = /** @type {Resource[]} */ (['status', 'notifications']);
const DECISION = /** @type {Resource[]} */ (['status', 'notifications', 'decisions']);

/**
 * @param {'claim.created' | 'claim.released'} type
 * @returns {EventSpec}
 */
const claimSpec = (type) => ({
  cat: 'claim',
  refresh: STATUS_NOTIF,
  describe(ev, p) {
    const cl = p.claims || [];
    const verb = type === 'claim.created' ? ' claimed ' : ' released ';
    /** @type {Child[]} */
    let main;
    const sub = [];
    if (cl.length === 1) {
      const c = cl[0];
      main = [who(ev), verb, code(c.pattern), c.symbol ? [' :: ', h('span', { class: 'sym' }, c.symbol)] : null, ' ', badge(c.mode, c.mode)];
    } else {
      const excl = cl.some((/** @type {any} */ c) => c.mode === 'exclusive');
      main = [who(ev), verb, plural(cl.length, 'pattern'), excl ? [' ', badge('exclusive', 'exclusive')] : null];
      sub.push(chipList(cl.map((/** @type {any} */ c) => c.pattern), 8, (s) => pathChip(s)));
    }
    if (type === 'claim.created' && p.intent_id) main.push(h('span', { class: 'muted' }, ' for an intent'));
    return { main, sub };
  },
});

/**
 * @param {'conflict.warned' | 'conflict.blocked'} type
 * @returns {EventSpec}
 */
const conflictSpec = (type) => ({
  cat: 'conflict',
  refresh: STATUS_NOTIF,
  describe(ev, p) {
    const sev = conflictSeverity(ev);
    const verb = type === 'conflict.blocked' ? ' was blocked from editing ' : ' was warned editing ';
    return {
      main: [agentOf(ev), verb, code(p.path || ''), ' ', badge(sev, sev)],
      sub: (p.conflicts || []).slice(0, 3).map((/** @type {Conflict} */ c) => inlineCode(c.message || '')),
    };
  },
  toast(ev, p) {
    const conflicts = /** @type {Conflict[]} */ (p.conflicts || []);
    if (type === 'conflict.blocked') {
      const first = conflicts[0];
      return { kind: 'block', title: `${ev.actor || 'An agent'}'s agent was blocked on ${p.path || 'a file'}`, body: first ? first.message : '', timeout: 9000 };
    }
    if (severityRank(conflictSeverity(ev)) < SEV_RANK.high) return null;
    const first = conflicts.find((c) => severityRank(c.severity) >= SEV_RANK.high) || conflicts[0];
    return { kind: 'high', title: `High-severity overlap on ${p.path || 'a file'}`, body: `${ev.actor || 'An agent'}: ${first ? first.message : ''}`, timeout: 8000 };
  },
});

/**
 * @param {string} verb
 * @returns {EventSpec}
 */
const intentClosedSpec = (verb) => ({
  cat: 'intent',
  refresh: STATUS_NOTIF,
  describe: (ev, p) => ({ main: [who(ev), verb, quote((p.intent || {}).title || '')], sub: handoff(p.handoff_note) }),
});

/** @type {Record<string, EventSpec>} */
export const EVENTS = {
  'project.created': {
    cat: 'project', refresh: STATUS,
    describe: (ev, p) => ({ main: ['Project ', quote(p.name || ''), ' was created'], sub: [] }),
  },
  'project.settings': {
    cat: 'project', refresh: ['status', 'me'],
    describe(ev, p) {
      const ch = Object.entries(p.changes || {}).map(([k, v]) => `${k.replace(/_/g, ' ')} → ${v}`);
      return { main: [who(ev), ' changed project settings'], sub: ch.length ? [ch.join(' · ')] : [] };
    },
  },
  'member.joined': {
    cat: 'project', refresh: STATUS,
    describe: (ev) => ({ main: [who(ev), ' joined the project'], sub: [] }),
  },
  'member.revoked': {
    cat: 'project', refresh: STATUS,
    describe: (ev, p) => ({
      main: [who(ev), ' revoked ', h('strong', null, p.member || '?'), "'s access"],
      sub: [[plural(p.ended_sessions || 0, 'session'), ' ended, ', plural(p.released_claims || 0, 'claim'), ' released']],
    }),
  },
  'member.token_rotated': {
    cat: 'project', refresh: [],
    describe: (ev) => ({ main: [who(ev), ' rotated their token'], sub: [] }),
  },
  'safety.flagged': {
    cat: 'conflict', refresh: [],
    describe: (ev, p) => ({
      main: ['Possible prompt injection in a ', h('strong', null, p.where || 'message'), ' from ', who(ev), ' ',
        badge((p.reasons || []).join(', ') || 'flagged', 'high')],
      sub: [['Agents were shown it as quoted text with a warning. Check with ', who(ev), ' that it was intended.']],
    }),
    toast: (ev, p) => ({ kind: 'high', title: `Possible prompt injection from ${ev.actor}`, body: `In a ${p.where || 'message'}: ${(p.reasons || []).join(', ')}`, timeout: 9000 }),
  },
  'session.started': {
    cat: 'session', refresh: STATUS,
    describe: (ev, p) => ({ main: [who(ev), ' started a ', h('strong', null, agentLabel(p.agent)), ' session', onBranch(p.branch)], sub: [] }),
  },
  'session.resumed': {
    cat: 'session', refresh: STATUS,
    describe: (ev, p) => ({ main: [who(ev), ' resumed a ', agentLabel(p.agent), ' session', onBranch(p.branch)], sub: [] }),
  },
  'session.focus': {
    cat: 'session', refresh: STATUS,
    describe: (ev, p) => ({ main: [agentOf(ev), ' is now working on ', quote(p.focus || '')], sub: [] }),
  },
  'session.status': {
    cat: 'session', refresh: STATUS,
    describe: (ev, p) => ({ main: [agentOf(ev), ` went ${p.status || 'idle'}`], sub: [] }),
  },
  'session.ended': {
    cat: 'session', refresh: STATUS,
    describe(ev, p) {
      const bits = [];
      if (p.released_claims) bits.push(`released ${plural(p.released_claims, 'claim')}`);
      if (p.paused_intents) bits.push(`paused ${plural(p.paused_intents, 'intent')}`);
      return { main: [who(ev), ' ended a session', bits.length ? ` (${bits.join(', ')})` : null], sub: [] };
    },
  },
  'session.expired': {
    cat: 'session', refresh: STATUS,
    describe: () => ({ main: ['A session expired after inactivity; its claims were released'], sub: [] }),
  },
  'intent.declared': {
    cat: 'intent', refresh: STATUS_NOTIF,
    describe(ev, p) {
      const intent = p.intent || {};
      return {
        main: [who(ev), intent.implicit ? ' started (inferred) ' : ' declared ', quote(intent.title || ''), p.overlaps ? [' ', badge(plural(p.overlaps, 'overlap'), 'medium')] : null],
        sub: intent.scope && intent.scope.length ? [chipList(intent.scope, 6, (s) => pathChip(s))] : [],
      };
    },
  },
  'intent.updated': {
    cat: 'intent', refresh: STATUS_NOTIF,
    describe(ev, p) {
      const intent = p.intent || {};
      const changes = /** @type {string[]} */ (p.changes || []);
      const other = changes.filter((c) => c !== 'updated_at' && c !== 'status');
      return {
        main: [who(ev), ' updated ', quote(intent.title || ''),
          intent.status && changes.includes('status') ? [' → ', badge(intent.status, intent.status)] : null],
        sub: other.length ? [`changed ${other.join(', ')}`] : [],
      };
    },
  },
  'intent.completed': intentClosedSpec(' completed '),
  'intent.abandoned': intentClosedSpec(' abandoned '),
  'claim.created': claimSpec('claim.created'),
  'claim.released': claimSpec('claim.released'),
  edit: {
    cat: 'edit', refresh: STATUS_NOTIF,
    describe: (ev, p) => ({
      // "editor": noticed by the person's daemon, outside any coding agent
      main: [p.tool === 'editor' ? [who(ev), ' (outside an agent)'] : agentOf(ev), ' edited ', code(p.path || ''), syms(p.symbols), lines(p.lines_added, p.lines_removed)],
      sub: [],
    }),
  },
  'merge.predicted': {
    cat: 'conflict', refresh: STATUS_NOTIF,
    describe(ev, p) {
      const members = /** @type {string[]} */ (p.members || []);
      const branches = /** @type {(string|null)[]} */ (p.branches || []);
      const sides = members.map((m, i) => [h('strong', null, m), onBranch(branches[i] || null)]);
      return {
        main: ['Merge conflict ahead in ', code(p.path || ''), ' ', badge(p.confidence || 'likely', 'high')],
        sub: sides.length === 2 ? [[sides[0], ' and ', sides[1], ' have overlapping unmerged changes']] : [],
      };
    },
    toast(ev, p, me) {
      const members = /** @type {string[]} */ (p.members || []);
      if (!members.some((m) => String(m).toLowerCase() === me.toLowerCase())) return null;
      const other = members.find((m) => String(m).toLowerCase() !== me.toLowerCase()) || 'a teammate';
      return { kind: 'high', title: `Merge conflict ahead in ${p.path || 'a file'}`, body: `Your unmerged changes overlap ${other}'s.`, timeout: 9000 };
    },
  },
  'github.pull_reviewed': {
    cat: 'project', refresh: STATUS,
    describe: (ev, p) => ({
      main: ['Pull request ', code(`${p.repo || ''}#${p.number || ''}`), ' reviewed: ',
        badge(p.findings ? plural(p.findings, 'overlap') : 'no overlaps', p.conclusion === 'failure' ? 'high' : p.findings ? 'medium' : 'low')],
      sub: [],
    }),
  },
  'conflict.warned': conflictSpec('conflict.warned'),
  'conflict.blocked': conflictSpec('conflict.blocked'),
  'handoff.requested': {
    cat: 'message', refresh: STATUS_NOTIF,
    describe: (ev, p) => ({
      main: [who(ev), ' requested a handoff of ', code(p.path || ''), (p.holders || []).length ? [' from ', h('strong', null, p.holders.join(', '))] : null],
      sub: [],
    }),
    toast(ev, p, me) {
      if (!(p.holders || []).some((/** @type {string} */ n) => String(n).toLowerCase() === me.toLowerCase())) return null;
      return { kind: 'high', title: `${ev.actor} needs ${p.path}`, body: 'They asked you to hand off your claim.', timeout: 9000 };
    },
  },
  message: {
    cat: 'message', refresh: ['notifications'],
    describe: (ev, p) => ({
      main: [who(ev), ' → ', h('strong', null, p.to === 'all' ? 'everyone' : p.to || '?')],
      sub: [h('span', { class: 'msg-body' }, p.body || '')],
    }),
    toast(ev, p, me) {
      const to = String(p.to || '');
      if (ev.actor === me || (to !== 'all' && to.toLowerCase() !== me.toLowerCase())) return null;
      return { kind: 'message', title: `Message from ${ev.actor || 'someone'}${to === 'all' ? ' to everyone' : ''}`, body: p.body || '', timeout: 9000 };
    },
  },
  'decision.recorded': {
    cat: 'decision', refresh: DECISION,
    describe(ev, p) {
      const d = p.decision || {};
      return {
        main: [who(ev), ' recorded decision ', quote(d.title || '')],
        sub: d.tags && d.tags.length ? [chipList(d.tags, 6, tagChip)] : [],
      };
    },
  },
  'decision.updated': {
    cat: 'decision', refresh: DECISION,
    describe(ev, p) {
      const d = p.decision || {};
      return { main: [who(ev), d.status === 'superseded' ? ' superseded decision ' : ' reinstated decision ', quote(d.title || '')], sub: [] };
    },
  },
};

/** Every event type the server can stream (named SSE events need one listener each). */
export const EVENT_TYPES = Object.keys(EVENTS);

/**
 * Spec for a type this build doesn't know yet (a newer server): file it under its prefix's category.
 * @param {string} type
 * @returns {EventSpec}
 */
function unknownSpec(type) {
  const prefix = type.split('.')[0];
  return {
    cat: CATEGORIES.some((c) => c.key === prefix) ? prefix : 'project',
    refresh: STATUS,
    describe: (ev) => ({ main: [who(ev), ' ', ev.type], sub: [] }),
  };
}

/** @param {string} type */
export const specOf = (type) => EVENTS[type] || unknownSpec(type);

/** @param {string} type */
export const categoryOf = (type) => specOf(type).cat;

/**
 * The event as a human sentence (`main`) plus optional detail lines (`sub`).
 * @param {EventRecord} ev
 * @returns {Sentence}
 */
export const describe = (ev) => specOf(ev.type).describe(ev, ev.payload || {});

/**
 * The toast this live event deserves for the signed-in member, if any.
 * @param {EventRecord} ev
 * @param {string} me signed-in member's name
 * @returns {ToastSpec | null}
 */
export function toastFor(ev, me) {
  const spec = specOf(ev.type);
  return spec.toast ? spec.toast(ev, ev.payload || {}, me) : null;
}
