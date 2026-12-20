# `step` for IntRange and FloatRange

Allow restricting a range to a grid of values, e.g. a port offset that must be a multiple of 10.
Add a keyword-only `step: int | float | None = None` parameter to `click.IntRange` and
`click.FloatRange`.

- When set, a value is accepted only if `(value - base) / step` is a whole number, where
  `base` is `min` if set, else 0. For `FloatRange` compare with a tolerance of `1e-9 * step`.
- Clamping happens first; a value that is not on the grid fails with a message containing
  `"step"` (e.g. `"3 is not a multiple of step 2 from 0."`).
- `step` must be positive, else `ValueError` at construction.
- The range description in help text adds `, step N` (e.g. `0<=x<=10, step 2`).
  Without `step`, help text must not change.
- Include `step` in `to_info_dict()`.
- Add a `.. versionchanged:: 8.6` note, an entry in `CHANGES.md` under a `## Version 8.6.0` section with `Unreleased`, and tests.
