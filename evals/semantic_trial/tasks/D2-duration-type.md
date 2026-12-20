# A duration parameter type

Add a `click.Duration` parameter type (exported from `click`, `name = "duration"`) for options like
`--timeout 1h30m`. It converts to `datetime.timedelta`.

- Accepted values: a plain non-negative integer of seconds (`90`), or one or more `<int><unit>` parts
  with units `d`, `h`, `m`, `s` in that order, without spaces (`1h30m`, `45s`, `2d`). A
  `timedelta` is returned unchanged.
- Anything else fails with `'<value>' is not a valid duration.`
- `click.Duration(max=timedelta(...))`: a longer value fails with
  `<value> is longer than the maximum <max>.`, both as compact durations, for example
  `2h 00m is longer than the maximum 1h 00m.`
- Durations are shown compactly, from whole seconds (fractions are dropped): under a minute `45s`,
  under an hour `2m 05s`, under a day `1h 02m`, otherwise `3d 04h`.
- Document it (docstring with a `.. versionchanged:: 8.6` or `.. versionadded:: 8.6` note) and add
  an entry to `CHANGES.md` under a `## Version 8.6.0` section with `Unreleased`.
- Add tests.
