# Respect NO_COLOR

Follow the `NO_COLOR` convention (no-color.org). When the environment variable `NO_COLOR` is set to
a non-empty value, Click must not emit ANSI styles where it decides automatically (`color=None`):
`click.echo` and `click.secho` strip them even when writing to a terminal.

- An explicit `color=True` (argument, or the context's `color`) still keeps them.
- An empty `NO_COLOR` is ignored.
- Document it (docstring with a `.. versionchanged:: 8.6` or `.. versionadded:: 8.6` note) and add
  an entry to `CHANGES.md` under a `## Version 8.6.0` section with `Unreleased`.
- Add tests.
