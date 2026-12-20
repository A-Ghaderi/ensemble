# Elapsed time in progress bars

Add `show_elapsed: bool = False` to `click.progressbar` (all of its overloads) and to `ProgressBar`.

- Add `ProgressBar.format_elapsed()`: the time since the bar started (`time.time() - self.start`),
  as a compact duration.
- When `show_elapsed=True`, `format_progress_line()` includes it, before the ETA.
- With `show_elapsed=False` (the default) the output must not change.
- Durations are shown compactly, from whole seconds (fractions are dropped): under a minute `45s`,
  under an hour `2m 05s`, under a day `1h 02m`, otherwise `3d 04h`.
- Document it (docstring with a `.. versionchanged:: 8.6` or `.. versionadded:: 8.6` note) and add
  an entry to `CHANGES.md` under a `## Version 8.6.0` section with `Unreleased`.
- Add tests.
