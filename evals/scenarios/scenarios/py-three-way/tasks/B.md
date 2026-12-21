# An agenda

Add `agenda(tasks, now) -> list[Task]` to `planner/schedule.py`: the open tasks (not done), overdue ones
first (earliest due first), then the rest by priority (most urgent first) and then by due date, with
tasks that have no due date last within their priority.
