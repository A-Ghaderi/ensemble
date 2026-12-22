"""`ensemble demo`: a pretend teammate on this machine's server shows what an agent is told."""

from __future__ import annotations

import os
import socket
import subprocess

import pytest

from ensemble.cli import app as cli
from ensemble.cli.commands import demo
from ensemble.client import Client, load_config

CART = """def total(items):
    subtotal = sum(i.price * i.qty for i in items)
    tax = subtotal * 0.2
    return subtotal + tax


def _helper():
    return 1
"""


def _git(repo, *args):
    # a name too: a CI runner's account has none for git to fall back on
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "a",
        "GIT_AUTHOR_EMAIL": "a@x",
        "GIT_COMMITTER_NAME": "a",
        "GIT_COMMITTER_EMAIL": "a@x",
    }
    subprocess.run(["git", *args], cwd=repo, check=True, env=env, capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    repo = tmp_path / "shop"
    (repo / "shop").mkdir(parents=True)
    (repo / "shop" / "cart.py").write_text(CART)
    (repo / "tests").mkdir()
    (repo / "tests" / "test_cart.py").write_text("def test_total():\n    assert True\n    assert True\n")
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Ada")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    monkeypatch.chdir(repo)
    return repo


def test_the_demo_picks_a_real_function_away_from_tests(repo):
    target = demo.pick_target(str(repo))
    assert target == demo.Target("shop/cart.py", "total")  # not the private helper, not the test


def test_the_demo_falls_back_to_a_file_without_code(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "README.md").write_text("hello\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "init")
    assert demo.pick_target(str(tmp_path)) == demo.Target("README.md", "")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_demo_shows_the_warning_then_takes_it_away(repo, capsys):
    try:
        assert cli.main(["up", "--port", str(_free_port()), "--agents", "none"]) == 0
        assert " demo (a pretend teammate" in capsys.readouterr().out
        assert cli.main(["demo"]) == 0
        shown = capsys.readouterr().out
        assert "Added a pretend teammate, demo-teammate" in shown
        assert "`total` in shop/cart.py" in shown
        assert "demo-teammate edited the same code `total`" in shown  # exactly what the agent is told
        assert "add input validation to total in shop/cart.py" in shown

        cfg = load_config(str(repo))
        mine = Client.from_config(cfg)
        warned = mine.check("shop/cart.py", ["total"])
        assert warned["decision"] == "warn"
        assert warned["ref"].startswith("w")
        assert cli.main(["demo"]) == 0  # again: same teammate, no second intent
        capsys.readouterr()
        live = [i for i in mine.list_intents(status="active") if i["member_name"] == "demo-teammate"]
        assert len(live) == 1

        assert cli.main(["demo", "--stop"]) == 0
        assert "stopped working" in capsys.readouterr().out
        assert not [i for i in mine.list_intents(status="active") if i["member_name"] == "demo-teammate"]
    finally:
        cli.main(["down"])


def test_the_demo_needs_this_machines_server(repo, capsys):
    assert cli.main(["demo"]) == 2
    assert "ensemble up" in capsys.readouterr().err
