# Schedule a task in a while

Add `schedule_in(task, text, now=None) -> Task` to `planner/schedule.py`: it schedules the task (with
`schedule`) for `now` plus a duration written like `"2h"` (as `planner/durations.py` reads it). `now`
defaults to the current time.
