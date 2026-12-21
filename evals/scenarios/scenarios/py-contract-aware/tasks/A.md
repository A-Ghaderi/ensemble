# Timezone-aware due dates only

Users in different time zones get wrong overdue lists because due dates are naive datetimes. From now
on `schedule(task, at)` in `planner/schedule.py` raises `ValueError` when `at` has no timezone, and
`overdue(tasks, now)` raises `ValueError` when `now` has none. Update the tests to use aware datetimes
(UTC is fine).
