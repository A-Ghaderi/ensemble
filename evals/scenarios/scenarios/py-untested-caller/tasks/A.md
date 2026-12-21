# Versioned task files

`save` in `planner/store.py` writes a bare JSON list, so we can't change the format later. Write
`{"version": 2, "tasks": [...]}` instead (the same task rows inside). `load` must read both the new
files and old ones (a bare list), so nobody loses their tasks.
