import pytest

from ensemble.cli import app
from ensemble.cli.commands.noise import minutes
from ensemble.humanize import parse_duration


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("90s", 90), ("30m", 1800), ("4h", 14400), ("2d", 172800), ("1w", 604800), (" 1.5H ", 5400), ("15", 900)],
)
def test_parse_duration(text, seconds):
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "soon", "4 hours", "-1h", "h"])
def test_bad_durations(text):
    with pytest.raises(ValueError):
        parse_duration(text)


def test_mute_keeps_minutes():
    assert minutes("2h") == 120
    assert minutes("90s") == 1.5


def test_claim_ttl_takes_durations():
    parser = app.build_parser()
    assert parser.parse_args(["claim", "src/x.py", "--ttl", "2h"]).ttl == 120
    assert parser.parse_args(["claim", "src/x.py", "--ttl", "45"]).ttl == 45
    with pytest.raises(SystemExit):
        parser.parse_args(["claim", "src/x.py", "--ttl", "soon"])
