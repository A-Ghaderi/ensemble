# Decimal durations

`parse_duration` in `planner/durations.py` only takes whole numbers. Accept decimals too: `1.5h` is
5400 seconds and `0.5d` is 43200 (round to the nearest second). A bare number still means minutes
(`"2.5"` is 150 seconds). Everything that works today keeps working.
