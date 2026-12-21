from datetime import datetime, timezone

import pytest

from planner.model import Task
from planner.schedule import overdue, schedule


def test_aware_only():
    with pytest.raises(ValueError):
        schedule(Task(1, "a"), datetime(2026, 1, 5))
    with pytest.raises(ValueError):
        overdue([], datetime(2026, 1, 5))
    t = schedule(Task(1, "a"), datetime(2026, 1, 5, tzinfo=timezone.utc))
    assert overdue([t], datetime(2026, 1, 6, tzinfo=timezone.utc)) == [t]
