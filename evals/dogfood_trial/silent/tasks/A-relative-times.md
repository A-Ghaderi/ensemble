# One helper for relative times: `relative()` instead of `ago()`

`ensemble.humanize.ago(ts, now)` turns a timestamp into `"4m ago"`. For a time in the future (a clock
a little ahead on a teammate's machine, or an expiry) it says `"just now"`, which hides the problem, so
callers have to pick between `ago()` and `until()` themselves and sometimes pick wrong.

Replace `ago()` with `relative(ts, now=None) -> str` in `src/ensemble/humanize.py`:

- past times read as today: `"just now"`, `"4m ago"`, `"3h ago"`, `"2d ago"`;
- future times read `"in 4m"`, `"in 3h"`, `"in 2d"` (within a minute: `"just now"`);
- a missing timestamp (`None` or `0`) reads `"never"`.

Remove `ago()` and change every caller to `relative()`, keeping what each shows today for past times.
Keep `until()` as it is. Add tests for `relative()`.
