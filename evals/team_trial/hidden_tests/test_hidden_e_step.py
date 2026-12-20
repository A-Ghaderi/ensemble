import pytest

import click


def test_int_step():
    t = click.IntRange(0, 10, step=2)
    assert t.convert(4, None, None) == 4
    with pytest.raises(click.BadParameter, match="step"):
        t.convert(3, None, None)


def test_int_step_from_min():
    t = click.IntRange(1, step=5)
    assert t.convert(11, None, None) == 11
    with pytest.raises(click.BadParameter, match="step"):
        t.convert(10, None, None)


def test_float_step():
    t = click.FloatRange(0, 1, step=0.1)
    assert t.convert(0.3, None, None) == pytest.approx(0.3)
    with pytest.raises(click.BadParameter, match="step"):
        t.convert(0.35, None, None)


def test_clamp_then_step():
    t = click.IntRange(0, 10, clamp=True, step=5)
    assert t.convert(50, None, None) == 10


def test_bad_step():
    with pytest.raises(ValueError):
        click.IntRange(0, 10, step=0)
    with pytest.raises(ValueError):
        click.FloatRange(0, 1, step=-0.5)


def test_help_text():
    @click.command()
    @click.option("--n", type=click.IntRange(0, 10, step=2), show_default=True)
    @click.option("--m", type=click.IntRange(0, 10))
    def cli(n, m):
        pass

    out = click.testing.CliRunner().invoke(cli, ["--help"]).output
    assert "0<=x<=10, step 2" in out
    assert "0<=x<=10]" in out


def test_info_dict():
    assert click.IntRange(0, 10, step=2).to_info_dict()["step"] == 2
    assert click.IntRange(0, 10).to_info_dict()["step"] is None
