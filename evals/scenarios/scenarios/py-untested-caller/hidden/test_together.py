import json
from datetime import datetime

from planner.export import to_csv
from planner.model import Task
from planner.store import save


def test_csv_of_a_versioned_file(tmp_path):
    path = tmp_path / "t.json"
    save([Task(1, "write", datetime(2026, 1, 2, 9, 0)), Task(2, "read", priority=1, done=True)], path)
    assert json.loads(path.read_text())["version"] == 2
    lines = to_csv(path).strip().replace("\r\n", "\n").splitlines()
    assert lines == ["id,title,due,priority,done", "1,write,2026-01-02T09:00:00,2,no", "2,read,,1,yes"]
