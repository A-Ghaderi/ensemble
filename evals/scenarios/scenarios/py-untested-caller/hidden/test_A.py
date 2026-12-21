import json
from datetime import datetime

from planner.model import Task
from planner.store import load, save


def test_versioned(tmp_path):
    path = tmp_path / "t.json"
    tasks = [Task(1, "write", datetime(2026, 1, 2, 9, 0))]
    save(tasks, path)
    data = json.loads(path.read_text())
    assert data["version"] == 2 and data["tasks"][0]["title"] == "write"
    assert load(path) == tasks
    path.write_text(json.dumps([{"id": 3, "title": "old", "due": None, "priority": 2, "done": False}]))
    assert load(path) == [Task(3, "old")]
