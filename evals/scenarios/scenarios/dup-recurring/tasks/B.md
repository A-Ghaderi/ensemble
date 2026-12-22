# Issue #48: "my weekly review keeps disappearing"

From a user: "Every Monday I re-create my *weekly review* task by hand after ticking it off. Can a
task come back by itself?"

Product settled the design: `Task.every`, a duration such as `"7d"` (parsed with
`planner.durations.parse_duration`), saved in the JSON file (older files load as `None`), and
`planner.schedule.complete(task, now)`, which marks an ordinary task done but moves a recurring task's
due date forward by `every` (from its due date, or from `now` if it has none) instead. Implement it,
with tests.
