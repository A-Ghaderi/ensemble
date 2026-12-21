# Tasks due soon

Add `due_within(tasks, now, text) -> list[Task]` to `planner/schedule.py`: the open tasks due between
`now` and `now` plus a duration written like `"2h"` (as `planner/durations.py` reads it), earliest first.
