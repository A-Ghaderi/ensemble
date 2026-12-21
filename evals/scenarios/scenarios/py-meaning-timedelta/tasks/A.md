# `parse_duration` should return a `timedelta`

`parse_duration` in `planner/durations.py` returns a number of seconds, and callers keep mixing up
seconds and minutes. Make it return a `datetime.timedelta` (`parse_duration("2h") == timedelta(hours=2)`;
a bare number still means minutes; bad input still raises `ValueError`). Update its callers and tests.
