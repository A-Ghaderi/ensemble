# One duration parser, returning a `timedelta`

`ensemble mute --for` parses times with `minutes()` in `src/ensemble/cli/commands/noise.py`, which
returns a float number of minutes. Other commands are about to take times too, and a float of minutes
is easy to misuse (is it minutes or seconds?).

Make one parser for the whole project:

- a new module `src/ensemble/durations.py` with `parse_duration(text: str) -> datetime.timedelta`.
  It accepts what `--for` accepts today (`30m`, `4h`, `2d`, and a bare number meaning minutes) and
  raises `ValueError` with a helpful message for anything else;
- `minutes()` is removed from `noise.py`; everything that used it uses `parse_duration` (the CLI turns
  a `ValueError` into its usual error message);
- `ensemble mute --for` keeps working exactly as before, with tests for the new module.
