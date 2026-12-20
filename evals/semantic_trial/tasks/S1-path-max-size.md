# Size limit for `click.Path`

Users pass huge files by mistake. Add `max_size: int | None = None` (bytes) to `click.Path`.

- When the value is an existing regular file larger than `max_size`, conversion fails with
  `File '<name>' is too large: <size> (limit <max_size>).`, sizes in human form, for example
  `File 'data.bin' is too large: 1.5 MB (limit 1.0 MB).`
- Directories, missing paths and `-` are not checked. `max_size=None` (the default) changes nothing.
- Sizes are shown in decimal units. Below 1000 bytes: the integer and ` B` (`999 B`). Otherwise one
  decimal and the largest unit, from `kB`, `MB`, `GB` and `TB`, that keeps the number below 1000
  (`1234` → `1.2 kB`, `1500000` → `1.5 MB`). Sizes of 1000 TB or more stay in `TB`.
- Document it (docstring with a `.. versionchanged:: 8.6` or `.. versionadded:: 8.6` note) and add
  an entry to `CHANGES.md` under a `## Version 8.6.0` section with `Unreleased`.
- Add tests.
