import pytest

from planner.durations import parse_duration


def test_units():
    assert parse_duration("30m") == 1800
    assert parse_duration("2h") == 7200
    assert parse_duration("1d") == 86400
    assert parse_duration("45") == 2700


def test_bad():
    with pytest.raises(ValueError):
        parse_duration("soon")
