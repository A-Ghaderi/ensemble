import pytest

from planner.durations import parse_duration


def test_combined():
    assert parse_duration("1h30m") == 5400
    assert parse_duration("2d4h") == 2 * 86400 + 4 * 3600
    assert parse_duration("45") == 2700 and parse_duration("2h") == 7200
    with pytest.raises(ValueError):
        parse_duration("30m1h")
