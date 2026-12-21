# Readable tasks

Give `Task` in `planner/model.py` a `__str__`: `[ ] write (due 2026-01-02 09:00)` for an open task with
a due date, `[x] read` for a done task without one (the box is `[x]` when done, and the due part is left
out when there is no due date).
