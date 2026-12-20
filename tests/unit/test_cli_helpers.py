"""Small CLI helpers: `ensemble mute` durations and descriptions, and why a local server did not start."""

from __future__ import annotations

import pytest

from ensemble.cli.commands.noise import describe, minutes
from ensemble.cli.context import CliError


@pytest.mark.parametrize(("text", "expected"), [("30m", 30), ("4h", 240), ("2d", 2880), ("90", 90), (" 1.5h ", 90)])
def test_durations(text, expected):
    assert minutes(text) == expected


@pytest.mark.parametrize("text", ["", "soon", "4 hours", "-1h"])
def test_bad_durations_say_what_is_expected(text):
    with pytest.raises(CliError, match="30m, 4h or 2d"):
        minutes(text)


def test_a_mute_reads_as_what_it_stops():
    assert (
        describe({"kind": "intent", "about": "sara", "path": "docs/**"})
        == "intent warnings about sara's work on docs/**"
    )
    assert describe({"kind": "", "about": "", "path": "a.py"}) == "warnings on a.py"


def test_a_failed_server_start_reports_what_the_server_said(tmp_path):
    from ensemble.cli.commands.quickstart import _log_tail

    log = tmp_path / "server.log"
    log.write_text("old run: fine\n")
    start = log.stat().st_size
    log.write_text(log.read_text() + "Traceback...\nModuleNotFoundError: No module named 'fastapi'\n\n")
    assert _log_tail(str(log), start) == "ModuleNotFoundError: No module named 'fastapi'"
    assert _log_tail(str(log), log.stat().st_size) == ""  # nothing new: no guess
    assert _log_tail(str(tmp_path / "missing.log"), 0) == ""
