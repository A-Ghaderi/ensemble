# Respect FORCE_COLOR

CI logs render ANSI colors, but Click strips them because the output is not a terminal. When the
environment variable `FORCE_COLOR` is set to a non-empty value, Click must keep ANSI styles where it
decides automatically (`color=None`): `click.echo` and `click.secho` keep them even when the output
is not a terminal.

- An explicit `color=False` (argument, or the context's `color`) still strips them.
- An empty `FORCE_COLOR` is ignored.
- Document it (docstring with a `.. versionchanged:: 8.6` or `.. versionadded:: 8.6` note) and add
  an entry to `CHANGES.md` under a `## Version 8.6.0` section with `Unreleased`.
- Add tests.
