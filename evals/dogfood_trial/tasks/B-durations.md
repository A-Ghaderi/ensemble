# One way to read durations

Durations are typed in several places, each parsed differently: `ensemble mute --for 4h` parses its
own `30m`/`4h`/`2d` forms, and `ensemble claim --ttl` only takes a number of minutes (`--ttl 120`, not
`--ttl 2h`).

Add one parser and use it in both places:
- `parse_duration(text: str) -> float` in `src/ensemble/humanize.py`, returning **seconds**. It accepts
  `90s`, `30m`, `4h`, `2d` and `1w` (any number, decimals allowed, spaces around ignored, upper or lower
  case); a bare number is minutes. Anything else raises `ValueError`.
- `ensemble mute --for` uses it (`minutes()` in `src/ensemble/cli/commands/noise.py` keeps its name,
  its return value in minutes and its error message).
- `ensemble claim --ttl` accepts the same forms (`--ttl 2h`); a bare number still means minutes, and a
  bad value is an argparse error. The flag is in `src/ensemble/cli/commands/coordinate.py`.

Done when both commands accept the new forms, with tests.
