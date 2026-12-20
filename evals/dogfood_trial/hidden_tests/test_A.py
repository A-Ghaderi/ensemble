import pytest

from ensemble.cli.commands.noise import minutes
from ensemble.cli.context import CliError


def test_weeks():
    assert minutes("1w") == 7 * 24 * 60
    assert minutes("2w") == 14 * 24 * 60


def test_the_limit_is_checked_in_the_cli():
    assert minutes("30d") == 30 * 24 * 60
    for too_long in ("31d", "5w"):
        with pytest.raises(CliError, match="30 days"):
            minutes(too_long)


def test_old_forms_still_work():
    assert (minutes("30m"), minutes("4h"), minutes("2d"), minutes("90")) == (30, 240, 2880, 90)
