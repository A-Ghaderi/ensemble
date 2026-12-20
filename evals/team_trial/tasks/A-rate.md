# Show throughput in progress bars

`click.progressbar` can show position, percent and ETA, but not how fast items are going.
Add a `show_rate: bool = False` parameter to `click.progressbar` (all of its overloads)
and to `ProgressBar`.

- Add a `ProgressBar.format_rate()` method. It returns the rate as items per second with
  one decimal and a `/s` suffix, for example `"12.5/s"`. The rate is `1 / time_per_iteration`.
  Return `""` while the rate is unknown (`time_per_iteration` is 0).
- When `show_rate=True`, `format_progress_line()` includes the rate after the ETA (or
  where the ETA would be) while the bar is not finished and the rate is known.
- With `show_rate=False` (the default), the output must not change.
- Document the parameter in the `progressbar` docstring with a `.. versionchanged:: 8.6`
  note, and add an entry to `CHANGES.md` under a `## Version 8.6.0` section with `Unreleased`.
- Add tests.
