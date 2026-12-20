import io

import pytest

import click


class TTY(io.StringIO):
    def isatty(self):
        return True


def styled(file, **kw):
    click.echo(click.style("hi", fg="red"), file=file, **kw)
    return "\x1b[" in file.getvalue()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    return monkeypatch


def test_terminal_keeps_color_by_default():
    assert styled(TTY())


def test_no_color_strips_on_a_terminal(_env):
    _env.setenv("NO_COLOR", "1")
    assert not styled(TTY())
    out = TTY()
    click.secho("hi", fg="red", file=out)
    assert "\x1b[" not in out.getvalue()


def test_explicit_color_wins(_env):
    _env.setenv("NO_COLOR", "1")
    assert styled(TTY(), color=True)


def test_empty_no_color_is_ignored(_env):
    _env.setenv("NO_COLOR", "")
    assert styled(TTY())


def test_pipes_still_strip(_env):
    assert not styled(io.StringIO())
