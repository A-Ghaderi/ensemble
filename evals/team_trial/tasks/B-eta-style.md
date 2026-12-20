# Human-friendly ETA in progress bars

The progress bar ETA is always `hh:mm:ss` (`00:00:45`), which is hard to read for short
or very long jobs. Add an `eta_style: Literal["clock", "human"] = "clock"` parameter to
`click.progressbar` (all of its overloads) and to `ProgressBar`.

- `"clock"` (the default) keeps today's output exactly.
- `"human"` makes `ProgressBar.format_eta()` return a compact duration:
  - under a minute: `"45s"`
  - under an hour: `"2m 05s"`
  - under a day: `"1h 02m"`
  - otherwise: `"3d 04h"`
  (seconds are truncated to whole seconds, as today).
- Any other value raises `ValueError`.
- Document the parameter in the `progressbar` docstring with a `.. versionchanged:: 8.6`
  note, and add an entry to `CHANGES.md` under a `## Version 8.6.0` section with `Unreleased`.
- Add tests.
