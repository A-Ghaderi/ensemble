// The single client-side store. Modules mutate `state` and then call notify(topic…); subscribers run once per
// microtask with the set of topics that changed, so a burst of updates renders once.

/** @typedef {import('./types.js').Topic} Topic */
/** @typedef {import('./types.js').Me} Me */
/** @typedef {import('./types.js').TeamStatus} TeamStatus */
/** @typedef {import('./types.js').EventRecord} EventRecord */
/** @typedef {import('./types.js').Notification} Notification */
/** @typedef {import('./types.js').Decision} Decision */
/** @typedef {import('./types.js').FileHistory} FileHistory */
/** @typedef {import('./types.js').ConnState} ConnState */

export const VIEWS = /** @type {const} */ (['overview', 'files', 'activity', 'decisions', 'messages', 'settings']);
/** @typedef {typeof VIEWS[number]} ViewName */

export const state = {
  /** @type {string | null} */ pid: null,
  /** @type {string | null} */ token: null,
  started: false,

  // server data
  /** @type {Me | null} */ me: null,
  /** @type {TeamStatus | null} */ status: null,
  /** @type {EventRecord[]} ascending by id, capped */ events: [],
  lastEventId: 0,
  /** @type {Notification[]} */ notifications: [],
  /** @type {Decision[] | null} includes superseded */ decisions: null,
  /** @type {FileHistory | null} */ lookup: null,
  /** Date.now() of the last successful status load. */ lastSync: 0,

  // connection
  /** @type {ConnState} */ conn: 'connecting',
  /** When the next automatic reconnect attempt happens (Date.now() ms), 0 when none is scheduled. */ retryAt: 0,

  // UI
  /** @type {ViewName} */ view: 'overview',
  feed: {
    paused: false,
    /** Live events that arrived while paused and match the filters. */ pending: 0,
    /** @type {Set<string>} enabled categories */ filters: new Set(),
    /** Highest event id the user has seen in the activity view. */ seenId: 0,
  },
  ui: {
    claimFilter: '',
    decQuery: '',
    showSuperseded: false,
    /** The settings form has unsaved edits; don't overwrite it with server values. */ settingsDirty: false,
  },
};

/** @type {Map<(changed: Set<Topic>) => void, Set<Topic>>} */
const subscribers = new Map();
/** @type {Set<Topic>} */
let pending = new Set();

/**
 * Run `fn` whenever any of `topics` changes. Returns an unsubscribe function.
 * @param {Topic[]} topics
 * @param {(changed: Set<Topic>) => void} fn
 */
export function subscribe(topics, fn) {
  subscribers.set(fn, new Set(topics));
  return () => subscribers.delete(fn);
}

/**
 * Mark topics as changed; subscribers are called once, after the current task's synchronous work.
 * @param {...Topic} topics
 */
export function notify(...topics) {
  const first = pending.size === 0;
  for (const t of topics) pending.add(t);
  if (first) queueMicrotask(flush);
}

function flush() {
  const changed = pending;
  pending = new Set();
  for (const [fn, topics] of subscribers) {
    for (const t of changed) {
      if (topics.has(t)) {
        try {
          fn(changed);
        } catch (e) {
          console.error(e); // one broken view must not stop the others from rendering
        }
        break;
      }
    }
  }
}

/** Forget everything loaded for the signed-in member (on sign-out). */
export function resetSessionData() {
  Object.assign(state, {
    token: null, me: null, status: null, events: [], lastEventId: 0, notifications: [], decisions: null, lookup: null,
  });
}
