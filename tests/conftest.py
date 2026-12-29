"""Shared, generic fixtures for the Ensemble test suite.

Kept deliberately small and collision-free: other test modules may define their own fixtures.
"""

from __future__ import annotations

import itertools
import os
import tempfile

import pytest

from ensemble.cli.context import SESSION_VARS
from ensemble.client.approvals import AGENT_MARKERS
from ensemble.integrations.agents import installer as agent_installer
from ensemble.server.semantic import lexical_judge
from ensemble.server.services import Ensemble
from ensemble.server.storage.database import Database
from support.team import FakeClock, Team


@pytest.fixture(autouse=True)
def _no_network_judge(monkeypatch):
    """Never let a test reach the Claude API (force the lexical judge) or leave a daemon behind."""
    monkeypatch.setenv("ENSEMBLE_SEMANTIC", "off")
    monkeypatch.setenv("ENSEMBLE_DAEMON", "off")  # hooks must not spawn background daemons from tests
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    # `ensemble down` removes a login service: never the developer's real one
    monkeypatch.setattr("ensemble.cli.service.supported", lambda: None)
    # `ensemble up` sets up the agents it finds: never the ones on the developer's machine
    monkeypatch.setattr("ensemble.integrations.agents.installer.detected", lambda *a, **k: [])
    # nor act as the coding agent that runs the tests in its shell
    for var in (*SESSION_VARS, *AGENT_MARKERS):
        monkeypatch.delenv(var, raising=False)
    # nor read the developer's Codex config (whether its Ensemble plugin is on)
    monkeypatch.setenv("CODEX_HOME", os.path.join(tempfile.gettempdir(), "ensemble-tests-no-codex-home"))


@pytest.fixture
def real_agent_detection(monkeypatch):
    """Undo the suite's stub: the real `detected` (call it with a home folder and `which` of your own)."""
    monkeypatch.setattr(agent_installer, "detected", _REAL_DETECTED)
    return _REAL_DETECTED


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture(scope="session")
def postgres_server(tmp_path_factory):
    """One embedded Postgres for the run (``ENSEMBLE_TEST_POSTGRES=1``): `db` gets a fresh database in it."""
    pgserver = pytest.importorskip("pgserver")
    server = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="stop")
    yield server
    server.cleanup()


@pytest.fixture
def db(request):
    """An empty database: SQLite in memory, or with ``ENSEMBLE_TEST_POSTGRES=1`` a new Postgres database."""
    if os.environ.get("ENSEMBLE_TEST_POSTGRES") != "1":
        d = Database(":memory:")
        yield d
        d.close()
        return
    from ensemble.server.storage.postgres import PostgresDatabase

    server = request.getfixturevalue("postgres_server")
    name = f"t{next(_DATABASES)}"
    server.psql(f"CREATE DATABASE {name};")
    d = PostgresDatabase(server.get_uri(name))
    yield d
    d.close()
    server.psql(f"DROP DATABASE {name};")


_DATABASES = itertools.count(1)
_REAL_DETECTED = agent_installer.detected


@pytest.fixture
def svc(db, clock) -> Ensemble:
    return Ensemble(db, judge=lexical_judge, clock=clock)


@pytest.fixture
def team(svc) -> Team:
    return Team(svc)
