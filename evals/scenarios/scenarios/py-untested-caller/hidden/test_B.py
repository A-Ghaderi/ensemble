from datetime import datetime

from planner.export import to_csv
from planner.model import Task
from planner.store import save

EXPECTED = "id,title,due,priority,done\n1,write,2026-01-02T09:00:00,2,no\n2,read,,1,yes"


def test_csv(tmp_path):
    path = tmp_path / "t.json"
    save([Task(1, "write", datetime(2026, 1, 2, 9, 0)), Task(2, "read", priority=1, done=True)], path)
    assert to_csv(path).strip().replace("\r\n", "\n") == EXPECTED
