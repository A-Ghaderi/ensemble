// Shapes of the HTTP API payloads the dashboard reads (mirrors server/records.py) and of the client store.
// Types only: import them in JSDoc with `@typedef {import('./types.js').Name} Name`.

/** @typedef {'info' | 'low' | 'medium' | 'high' | 'block'} Severity */
/** @typedef {'advisory' | 'guarded' | 'strict'} Policy */
/** @typedef {'exclusive' | 'soft'} ClaimMode */
/** @typedef {'active' | 'blocked' | 'paused' | 'done' | 'abandoned'} IntentStatus */
/** @typedef {'active' | 'superseded'} DecisionStatus */
/** @typedef {'admin' | 'member'} Role */
/** @typedef {'active' | 'idle' | 'ended'} SessionStatus */

/**
 * @typedef {object} ProjectSettings
 * @property {Policy} policy
 * @property {number} recent_edit_minutes
 * @property {number} auto_claim_minutes
 * @property {number} intent_claim_hours
 * @property {number} session_idle_minutes
 * @property {number} session_expire_minutes
 * @property {number} notification_dedupe_minutes
 */

/** @typedef {{id: string, name: string, settings: ProjectSettings, created_at: number}} Project */
/** @typedef {{id: string, project_id: string, name: string, role: Role, created_at: number}} Member */

/**
 * @typedef {object} Session
 * @property {string} id
 * @property {string} member_id
 * @property {string} member_name
 * @property {string} agent            claude-code | codex | cursor | mcp | cli | other
 * @property {string | null} branch
 * @property {string | null} focus
 * @property {SessionStatus} status
 * @property {number} started_at
 * @property {number} last_seen
 */

/**
 * @typedef {object} Intent
 * @property {string} id
 * @property {string} member_id
 * @property {string} member_name
 * @property {string | null} session_id
 * @property {string} title
 * @property {string} description
 * @property {string[]} scope
 * @property {string[]} symbols
 * @property {boolean} [implicit]       inferred from the agent's prompt and edits (it declared nothing)
 * @property {string[]} [signatures]   header lines of the definitions its session wrote
 * @property {IntentStatus} status
 * @property {string | null} handoff_note
 * @property {number} created_at
 * @property {number} updated_at
 */

/**
 * @typedef {object} Claim
 * @property {string} id
 * @property {string} member_id
 * @property {string} member_name
 * @property {string | null} session_id
 * @property {string | null} intent_id
 * @property {string} pattern
 * @property {string | null} symbol
 * @property {ClaimMode} mode
 * @property {'manual' | 'intent' | 'auto'} source
 * @property {string | null} reason
 * @property {number} created_at
 * @property {number} expires_at
 */

/**
 * @typedef {object} Edit
 * @property {number} id
 * @property {string} member_name
 * @property {string} path
 * @property {string[]} symbols
 * @property {string | null} tool
 * @property {number} lines_added
 * @property {number} lines_removed
 * @property {number} created_at
 */

/** @typedef {{path: string, edits: number, members: string[], last_at: number}} HotFile */

/**
 * @typedef {object} Decision
 * @property {string} id
 * @property {string} member_name
 * @property {string} title
 * @property {string} body
 * @property {string[]} tags
 * @property {DecisionStatus} status
 * @property {number} created_at
 */

/**
 * @typedef {object} Notification
 * @property {number} id
 * @property {string} kind               message | edit_impact | intent_overlap | claim_overlap | ...
 * @property {Severity} severity
 * @property {string} title              may contain `backticks` around paths and symbols
 * @property {string} body
 * @property {{by?: string, from?: string} & Record<string, unknown>} ref
 * @property {number} created_at
 * @property {number | null} delivered_at
 */

/** @typedef {{kind: string, severity: Severity, member: string, message: string, at: number}} Conflict */

/**
 * One entry of the project's event log (`GET /events`, and each SSE message).
 * `payload` depends on `type`; see the EVENTS table in events.js for the fields each type uses.
 * @typedef {object} EventRecord
 * @property {number} id                 monotonically increasing per project
 * @property {string} type               e.g. "edit", "conflict.blocked"
 * @property {string | null} actor       member name
 * @property {Record<string, any>} payload
 * @property {number} created_at         unix seconds
 */

/**
 * `GET /status`.
 * @typedef {object} TeamStatus
 * @property {Project} project
 * @property {Member[]} members
 * @property {Session[]} sessions        non-ended
 * @property {Intent[]} intents          active | blocked | paused
 * @property {Claim[]} claims            active
 * @property {HotFile[]} hot_files       last 24h
 * @property {Decision[]} decisions
 */

/** `GET /me`. @typedef {{member: Member, project: Project}} Me */

/**
 * `GET /files?path=`.
 * @typedef {object} FileHistory
 * @property {string} path
 * @property {Claim[]} claims
 * @property {Edit[]} recent_edits
 * @property {Intent[]} intents
 * @property {string[]} dependents
 * @property {string[]} [imports]
 */

/** @typedef {'connecting' | 'live' | 'down'} ConnState */

/**
 * Store topics: what changed. Views subscribe to the topics they render.
 * @typedef {'me' | 'status' | 'events' | 'feed' | 'notifications' | 'decisions' | 'lookup' | 'view' | 'conn' | 'ui' | 'clock'} Topic
 */

export {};
