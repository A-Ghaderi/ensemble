import pytest

from planner.durations import parse_duration


def test_decimals():
    assert parse_duration("1.5h") == 5400
    assert parse_duration("0.5d") == 43200
    assert parse_duration("2.5") == 150
    with pytest.raises(ValueError):
        parse_duration("1.h")
