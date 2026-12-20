# Public `click.format_duration` helper

CLI authors often print elapsed or remaining time. Add a public helper
`click.format_duration(seconds: float) -> str` in `click/utils.py` and export it from
`click/__init__.py`.

- Seconds are truncated to whole seconds.
  - under a minute: `"45s"` (`0` gives `"0s"`)
  - under an hour: `"2m 05s"`
  - under a day: `"1h 02m"`
  - otherwise: `"3d 04h"`
- A negative value raises `ValueError`.
- Add it to the API docs (`docs/api.md`, Utilities), with a
  `.. versionadded:: 8.6` note in the docstring, and an entry in `CHANGES.md` under a `## Version 8.6.0` section with `Unreleased`.
- Add tests.
