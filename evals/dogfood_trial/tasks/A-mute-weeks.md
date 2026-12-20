# `ensemble mute --for` should take weeks, and say the limit

`ensemble mute PATH --for TIME` stops your warnings about PATH for a while. Today TIME can be minutes,
hours or days (`30m`, `4h`, `2d`). People ask for weeks: `--for 1w`, `--for 2w`.

The server refuses a mute longer than 30 days, but the CLI sends the request anyway and the user gets
a server error. Refuse it in the CLI instead, before anything is sent, with a message that says the
limit is 30 days.

Done when:
- `--for 1w` and `--for 2w` work (a week is 7 days), and the `--for` help mentions weeks;
- `--for 31d` or `--for 5w` fails in the CLI with a message that mentions 30 days; `--for 30d` works;
- the existing duration forms keep working, with tests for the new behaviour.

The code is in `src/ensemble/cli/commands/noise.py` (`minutes()`).
