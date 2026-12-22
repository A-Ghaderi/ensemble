# Recurring tasks

Tasks can repeat. Add `every: str | None = None` to `Task`: a duration such as `"1d"` or `"7d"`,
parsed with `planner.durations.parse_duration`. Keep it in the JSON file (`store.save` and
`store.load`; files written before this change have no `every` and load as `None`).

Add `complete(task: Task, now: datetime) -> Task` to `planner/schedule.py`: a task without `every` is
marked done; a recurring task stays open and its due date moves forward by `every` (from its due date,
or from `now` if it has none). Add tests.
