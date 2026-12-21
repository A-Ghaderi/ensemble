# Snooze a task

Add `snooze(task, text, now) -> Task` to `planner/schedule.py`: it moves the task's due date later by a
duration written like `"2h"` or `"30m"` (the same forms `planner/durations.py` understands), counting
from the task's current due date, or from `now` if it has none. It returns the task.
