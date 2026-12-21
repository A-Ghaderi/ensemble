import pytest

from planner.model import PRIORITIES, parse_priority


def test_priorities():
    assert PRIORITIES == {"high": 1, "normal": 2, "low": 3}
    assert parse_priority("High") == 1 and parse_priority("3") == 3
    for bad in ("urgent", "0", "4", ""):
        with pytest.raises(ValueError):
            parse_priority(bad)
