import pytest

import click


def test_bytes_with_length():
    bar = click.progressbar(length=10_000_000, unit="bytes")
    bar.pos = 1_234_567
    assert bar.format_pos() == "1.2 MB/10.0 MB"


def test_bytes_small_and_unknown_length():
    bar = click.progressbar((x for x in range(3)), unit="bytes")  # length unknown
    bar.pos = 999
    assert bar.format_pos() == "999 B"
    bar.pos = 1234
    assert bar.format_pos() == "1.2 kB"


def test_items_default_unchanged():
    bar = click.progressbar(length=10)
    bar.pos = 5
    assert bar.format_pos() == "5/10"


def test_bad_unit():
    with pytest.raises(ValueError):
        click.progressbar(length=10, unit="bits")
