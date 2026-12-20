from types import SimpleNamespace

import pytest

import ensemble.cli.commands.coordinate as coordinate
from ensemble.cli import app as cli


@pytest.fixture
def sent(tmp_path, monkeypatch):
    calls = []

    def claim(**kwargs):
        calls.append(kwargs)
        return {"claims": [], "conflicts": []}

    project = SimpleNamespace(root=str(tmp_path), client=SimpleNamespace(claim=claim))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(coordinate, "require_project", lambda *a, **k: project)
    return calls


def test_ttl_takes_hours(sent):
    assert cli.main(["claim", "docs/**", "--ttl", "2h"]) == 0
    assert float(sent[-1]["ttl_minutes"]) == 120


def test_a_bare_number_is_still_minutes(sent):
    assert cli.main(["claim", "docs/**", "--ttl", "45"]) == 0
    assert float(sent[-1]["ttl_minutes"]) == 45


def test_a_bad_ttl_fails_before_sending(sent, capsys):
    try:
        code = cli.main(["claim", "docs/**", "--ttl", "soon"])
    except SystemExit as exit_:  # argparse refused it
        code = exit_.code
    assert code not in (0, None)
    assert not sent
