# Export tasks to CSV

A teammate wants their tasks in a spreadsheet. Add `planner/export.py` with `to_csv(path) -> str`: it
reads a tasks file (as written by `planner.store.save`) and returns CSV text, a header
`id,title,due,priority,done` and one line per task: `due` in ISO format or empty, `done` as `yes`/`no`.
It's a quick script; keep it small.
