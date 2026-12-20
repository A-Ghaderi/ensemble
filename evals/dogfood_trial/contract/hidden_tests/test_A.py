from datetime import timedelta

import pytest
from ensemble.durations import parse_duration

import ensemble.cli.commands.noise as noise


def test_parse_duration_returns_timedeltas():
    assert parse_duration("30m") == timedelta(minutes=30)
    assert parse_duration("4h") == timedelta(hours=4)
    assert parse_duration("2d") == timedelta(days=2)
    assert parse_duration("90") == timedelta(minutes=90)


def test_bad_values_raise_value_error():
    for bad in ("soon", "", "4x"):
        with pytest.raises(ValueError):
            parse_duration(bad)


def test_the_old_minutes_helper_is_gone():
    assert not hasattr(noise, "minutes")
