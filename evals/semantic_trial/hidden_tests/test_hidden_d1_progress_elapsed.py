import time

import click


def _bar(**kw):
    return click.progressbar(range(10), **kw)


def test_format_elapsed():
    bar = _bar(show_elapsed=True)
    for ago, want in [(45.7, "45s"), (125.4, "2m 05s"), (3725, "1h 02m"), (3 * 86400 + 4 * 3600 + 60, "3d 04h")]:
        bar.start = time.time() - ago
        assert bar.format_elapsed() == want


def test_elapsed_in_line_only_when_asked():
    bar = _bar(show_elapsed=True)
    bar.start = time.time() - 125.4
    bar.pos = 1
    assert "2m 05s" in bar.format_progress_line()
    plain = _bar()
    plain.start = time.time() - 125.4
    plain.pos = 1
    assert "2m 05s" not in plain.format_progress_line()
