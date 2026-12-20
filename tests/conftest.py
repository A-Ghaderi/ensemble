"""Shared, generic fixtures for the Ensemble test suite.

Kept deliberately small and collision-free: other test modules may define their own fixtures.
"""

from __future__ import annotations

import pytest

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


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


@pytest.fixture
def svc(db, clock) -> Ensemble:
    return Ensemble(db, judge=lexical_judge, clock=clock)


@pytest.fixture
def team(svc) -> Team:
    return Team(svc)
