import click


def _bar(**kw):
    return click.progressbar(range(100), **kw)


def test_rate_unknown_is_empty():
    assert _bar(show_rate=True).format_rate() == ""


def test_rate_format():
    bar = _bar(show_rate=True)
    bar.avg = [0.08]
    assert bar.format_rate() == "12.5/s"


def test_rate_in_progress_line():
    bar = _bar(show_rate=True)
    bar.avg = [0.08]
    bar.pos = 10
    assert "12.5/s" in bar.format_progress_line()


def test_rate_off_by_default_keeps_output():
    bar = _bar()
    bar.avg = [0.08]
    bar.pos = 10
    assert "/s" not in bar.format_progress_line()


def test_rate_hidden_when_finished():
    bar = _bar(show_rate=True)
    bar.avg = [0.08]
    bar.pos = 100
    bar.finished = True
    assert "12.5/s" not in bar.format_progress_line()
