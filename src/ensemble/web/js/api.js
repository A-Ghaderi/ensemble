// HTTP client for the project API: bearer auth, JSON in/out, and one error type. Connectivity side effects
// (sign out on 401, offline banner on network errors) are injected by main.js through configureApi().

import { noteServerDate } from './clock.js';
import { state } from './state.js';

/** Thrown for every failed call. `status` is the HTTP status, or 0 when the server could not be reached. */
export class ApiError extends Error {
  /**
   * @param {number} status
   * @param {string} detail human-readable reason (the server's `detail`)
   */
  constructor(status, detail) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

const hooks = {
  /** @type {() => void} the token was rejected */ unauthorized: () => {},
  /** @type {() => void} network error or gateway error */ unreachable: () => {},
  /** @type {() => void} a call succeeded */ reachable: () => {},
};

/** @param {Partial<typeof hooks>} h */
export function configureApi(h) {
  Object.assign(hooks, h);
}

/**
 * Turn FastAPI's `detail` (a string, or a list of validation errors) into one message.
 * @param {any} data
 * @param {number} status
 */
function errorMessage(data, status) {
  const d = data && data.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map((x) => x.msg || String(x)).join('; ');
  return `HTTP ${status}`;
}

/**
 * Call `/api/v1/p/{project}{path}` as the signed-in member.
 * @template T
 * @param {'GET' | 'POST' | 'PATCH'} method
 * @param {string} path e.g. "/status" (query strings must already be encoded)
 * @param {unknown} [body] JSON-encoded when given
 * @returns {Promise<T>}
 * @throws {ApiError}
 */
export async function api(method, path, body) {
  /** @type {Record<string, string>} */
  const headers = { Authorization: `Bearer ${state.token}` };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  let res;
  try {
    res = await fetch(`/api/v1/p/${encodeURIComponent(state.pid || '')}${path}`, {
      method, headers, cache: 'no-store', body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    hooks.unreachable();
    throw new ApiError(0, "Can't reach the Ensemble server");
  }
  noteServerDate(res);
  if (res.status === 401) {
    hooks.unauthorized();
    throw new ApiError(401, 'unauthorized');
  }
  if (res.status === 502 || res.status === 503 || res.status === 504) {
    hooks.unreachable();
    throw new ApiError(0, `Server unavailable (HTTP ${res.status})`);
  }
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) throw new ApiError(res.status, errorMessage(data, res.status));
  hooks.reachable();
  return data;
}

/** Unauthenticated liveness probe; never throws. */
export async function healthy() {
  try {
    return (await fetch('/api/v1/health', { cache: 'no-store' })).ok;
  } catch {
    return false;
  }
}

/**
 * URL of the live event stream. EventSource can't send headers, so instead of the token (which would end
 * up in proxy logs) the URL carries a single-use ticket that expires within a minute.
 * @param {number} after last event id already seen
 * @param {string} ticket from POST /stream-ticket
 */
export function streamUrl(after, ticket) {
  return `/api/v1/p/${encodeURIComponent(state.pid || '')}/stream?ticket=${encodeURIComponent(ticket)}&after=${after}`;
}

/** Swallow an expected failure (already surfaced by the hooks). */
export const ignore = () => {};
