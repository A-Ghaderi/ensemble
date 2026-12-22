import json
from datetime import datetime

from planner import store
from planner.model import Task
from planner.schedule import complete


def test_the_weekly_review_comes_back(tmp_path):
    review = Task(7, "weekly review", due=datetime(2026, 3, 2, 9), every="7d")
    store.save([review], tmp_path / "tasks.json")
    (review,) = store.load(tmp_path / "tasks.json")
    complete(review, datetime(2026, 3, 2, 11))
    assert not review.done
    assert review.due == datetime(2026, 3, 9, 9)


def test_files_from_before_still_load(tmp_path):
    old = [{"id": 1, "title": "x", "due": None, "priority": 2, "done": False}]
    (tmp_path / "old.json").write_text(json.dumps(old))
    assert store.load(tmp_path / "old.json")[0].every is None
