# Combined durations

`parse_duration` in `planner/durations.py` takes one unit at a time. Make it also accept combinations
in decreasing order with no spaces between parts, like `1h30m` (5400 seconds) and `2d4h`. Everything
that works today keeps working, and it still returns seconds.
