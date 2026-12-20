# Byte sizes in progress bars

Progress bars for downloads show `1234567/10000000`, which nobody can read. Add
`unit: Literal["items", "bytes"] = "items"` to `click.progressbar` (all of its overloads) and to
`ProgressBar`.

- With `unit="bytes"`, `ProgressBar.format_pos()` shows sizes: `1.2 MB/10.0 MB` (position/length),
  or `1.2 MB` when the length is unknown.
- `"items"` (the default) keeps today's output exactly. Any other value raises `ValueError`.
- Sizes are shown in decimal units. Below 1000 bytes: the integer and ` B` (`999 B`). Otherwise one
  decimal and the largest unit, from `kB`, `MB`, `GB` and `TB`, that keeps the number below 1000
  (`1234` → `1.2 kB`, `1500000` → `1.5 MB`). Sizes of 1000 TB or more stay in `TB`.
- Document it (docstring with a `.. versionchanged:: 8.6` or `.. versionadded:: 8.6` note) and add
  an entry to `CHANGES.md` under a `## Version 8.6.0` section with `Unreleased`.
- Add tests.
