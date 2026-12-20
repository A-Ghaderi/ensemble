// The server's clock as seen from this browser. Timestamps in API payloads are server time (unix seconds), so
// relative times and lease countdowns must not drift with a wrong client clock.

let skew = 0; // server clock - client clock, seconds

/** Current server time, unix seconds. */
export function serverNow() {
  return Date.now() / 1000 + skew;
}

/**
 * Learn the clock skew from a response's `Date` header.
 * @param {Response} res
 */
export function noteServerDate(res) {
  const d = res.headers.get('date');
  if (!d) return;
  const t = Date.parse(d);
  if (Number.isNaN(t)) return;
  const s = t / 1000 - Date.now() / 1000;
  // Date has 1 s resolution; only correct for meaningful drift.
  skew = Math.abs(s) > 3 ? s : 0;
}
