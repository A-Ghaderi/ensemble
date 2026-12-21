from datetime import timedelta

import pytest

from planner.durations import parse_duration


def test_timedelta():
    assert parse_duration("2h") == timedelta(hours=2)
    assert parse_duration("45") == timedelta(minutes=45)
    with pytest.raises(ValueError):
        parse_duration("soon")
