import pytest

import click


def _eta(seconds, style):
    bar = click.progressbar(range(10), eta_style=style)
    bar.eta_known = True
    bar.avg = [seconds]
    bar.pos = 9  # one item left: eta == seconds
    return bar.format_eta()


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(45, "45s"), (45.9, "45s"), (125, "2m 05s"), (3720, "1h 02m"), (273600, "3d 04h"), (0.4, "0s")],
)
def test_human(seconds, text):
    assert _eta(seconds, "human") == text


def test_clock_default_unchanged():
    assert _eta(125, "clock") == "00:02:05"
    bar = click.progressbar(range(10))
    bar.eta_known = True
    bar.avg = [125]
    bar.pos = 9
    assert bar.format_eta() == "00:02:05"


def test_bad_style():
    with pytest.raises(ValueError):
        click.progressbar(range(10), eta_style="fancy")
