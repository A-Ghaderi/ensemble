import pytest

import click


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "0s"),
        (45, "45s"),
        (59.99, "59s"),
        (60, "1m 00s"),
        (125, "2m 05s"),
        (3720, "1h 02m"),
        (86399, "23h 59m"),
        (86400, "1d 00h"),
        (273600, "3d 04h"),
    ],
)
def test_format_duration(seconds, text):
    assert click.format_duration(seconds) == text


def test_negative():
    with pytest.raises(ValueError):
        click.format_duration(-1)


def test_exported():
    from click.utils import format_duration

    assert click.format_duration is format_duration
