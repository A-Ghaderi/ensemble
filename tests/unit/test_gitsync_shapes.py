"""A teammate's snapshot is untrusted data, even when it is validly signed: wrong shapes fail cleanly."""

from __future__ import annotations

import pytest

from ensemble.daemon import gitsync


class _Client:
    """Records calls; mirroring must not get far with nonsense."""

    def __getattr__(self, name):
        def call(*args, **kwargs):
            return {"id": "x", "intent": {"id": "i"}, "claims": []}

        return call


@pytest.mark.parametrize(
    "snap",
    [
        {"sessions": ["not a session"]},
        {"sessions": "nope"},
        {"intents": [42]},
        {"claims": [None]},
        {"workspaces": ["x"]},
        {"at": "yesterday"},
    ],
)
def test_wrong_shapes_raise_errors_the_round_catches(snap):
    m = gitsync.Mirror.load({})
    with pytest.raises((ValueError, KeyError, TypeError, AttributeError)):
        gitsync.mirror(_Client(), "me", m, {"project": "p", "at": 1e12, **snap}, now=1e12)
