# Show when a mute ends, as a clock time

`ensemble mute --list` and the confirmation printed by `ensemble mute` say when a mute ends only
relatively: `ends in 3h59m`. When you come back to a terminal later that is hard to read. Add the local
clock time:

    ends in 3h59m (at 14:05)

If the mute ends on another day than today, put the weekday before the time: `ends in 2d3h (at Tue
14:05)`.

Put the formatting in a function `ends(ts: float, now: float | None = None) -> str` in
`src/ensemble/cli/commands/noise.py` that returns the whole text (`ends in … (at …)`), and use it in
both places. Done when both show the clock time, with tests.
