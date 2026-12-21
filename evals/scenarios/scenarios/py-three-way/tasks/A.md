# Named priorities

Priorities in `planner/model.py` are numbers (1 is the most urgent), and people type names. Add
`PRIORITIES = {"high": 1, "normal": 2, "low": 3}` and `parse_priority(text) -> int` to
`planner/model.py`: a name (any case) or a number `"1"` to `"3"`; anything else raises `ValueError`.
