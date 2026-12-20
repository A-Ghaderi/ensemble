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


def test_pipe_strips_by_default():
    assert not styled(io.StringIO())


def test_force_color_keeps_on_a_pipe(_env):
    _env.setenv("FORCE_COLOR", "1")
    assert styled(io.StringIO())
    out = io.StringIO()
    click.secho("hi", fg="red", file=out)
    assert "\x1b[" in out.getvalue()


def test_explicit_no_color_wins(_env):
    _env.setenv("FORCE_COLOR", "1")
    assert not styled(io.StringIO(), color=False)


def test_empty_force_color_is_ignored(_env):
    _env.setenv("FORCE_COLOR", "")
    assert not styled(io.StringIO())


def test_terminal_unchanged(_env):
    assert styled(TTY())
