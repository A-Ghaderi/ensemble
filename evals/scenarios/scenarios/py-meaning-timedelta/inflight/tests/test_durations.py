from datetime import timedelta

import pytest

from planner.durations import parse_duration


def test_units():
    assert parse_duration("30m") == timedelta(minutes=30)
    assert parse_duration("45") == timedelta(minutes=45)


def test_bad():
    with pytest.raises(ValueError):
        parse_duration("soon")
