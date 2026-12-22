"""Secrets on disk are readable by their owner only: the member token and the git-sync signing key."""

from __future__ import annotations

import os
import stat
import sys

import pytest

from ensemble.client.config import credentials_path, save_credentials
from ensemble.daemon import signing

# Unix modes: on Windows the files sit in the user's profile, private by its default access rules
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")


def _mode(path: str) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_the_credentials_file_is_private_even_when_replaced(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("ENSEMBLE_CREDENTIALS", raising=False)
    old = os.umask(0)  # a careless umask must not leak the token
    try:
        save_credentials({"http://x|p": {"token": "ens_secret"}})
        save_credentials({"http://x|p": {"token": "ens_rotated"}})
    finally:
        os.umask(old)
    assert _mode(credentials_path()) == 0o600


@pytest.mark.skipif(not signing.available(), reason="no ssh-keygen")
def test_the_signing_key_is_private(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert signing.public_key().startswith("ssh-ed25519 ")
    key = signing._key_path()
    assert _mode(key) == 0o600
    assert _mode(os.path.dirname(key)) & 0o077 == 0
