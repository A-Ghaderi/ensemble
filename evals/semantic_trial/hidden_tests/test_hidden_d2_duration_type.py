from datetime import timedelta

import pytest

import click
from click.testing import CliRunner


def _cli(**kw):
    @click.command()
    @click.option("--t", type=click.Duration(**kw))
    def cli(t):
        click.echo(repr(t.total_seconds()))

    return cli


def test_parse():
    d = click.Duration()
    assert d.name == "duration"
    assert d.convert("90", None, None) == timedelta(seconds=90)
    assert d.convert("1h30m", None, None) == timedelta(hours=1, minutes=30)
    assert d.convert("45s", None, None) == timedelta(seconds=45)
    assert d.convert("2d", None, None) == timedelta(days=2)
    assert d.convert(timedelta(minutes=3), None, None) == timedelta(minutes=3)


def test_invalid():
    for bad in ["1x", "", "1m1h", "-5", "1h 30m", "h"]:
        with pytest.raises(click.BadParameter, match="is not a valid duration"):
            click.Duration().convert(bad, None, None)
    res = CliRunner().invoke(_cli(), ["--t", "1x"])
    assert res.exit_code == 2
    assert "is not a valid duration" in res.output


def test_max_with_compact_durations():
    res = CliRunner().invoke(_cli(max=timedelta(hours=1)), ["--t", "2h"])
    assert res.exit_code == 2
    assert "2h 00m" in res.output
    assert "1h 00m" in res.output
    assert CliRunner().invoke(_cli(max=timedelta(hours=1)), ["--t", "59m"]).output == "3540.0\n"
    res = CliRunner().invoke(_cli(max=timedelta(seconds=30)), ["--t", "125"])
    assert "2m 05s" in res.output
    assert "30s" in res.output
