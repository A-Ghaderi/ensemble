"""Signed git sync snapshots: proof that a snapshot comes from the machine that synced under that name before.

Anyone who can push to the repository can write ``refs/ensemble/v1/members/<name>``, so without this a
teammate (or a leaked deploy key) could pose as someone else: invent their intents, claims and messages.
Each machine keeps an Ed25519 key (``~/.local/share/ensemble/sync/signing_key``, made on first use) and
signs every snapshot with ``ssh-keygen -Y sign``, the same mechanism git uses to sign commits with SSH
keys. Teammates pin the key the first time they see a name (trust on first use) and refuse snapshots on
that name's ref that the pinned key did not sign. Someone who moves to a new machine gets a new key;
their teammates run ``ensemble sync --trust NAME`` once to accept it.

Standard library and OpenSSH's ``ssh-keygen`` (8.1 or newer) only: the daemon loads it. Without
``ssh-keygen`` snapshots go out unsigned and are taken as they are, as before signing existed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

NAMESPACE = "ensemble-sync"
"""Signatures made for git sync can't be passed off as signatures for anything else (``-n``)."""
PRINCIPAL = "teammate"
TIMEOUT = 10.0


def _key_path() -> str:
    from .gitsync import data_home  # noqa: PLC0415 (gitsync imports this module)

    return os.path.join(data_home(), "sync", "signing_key")


def available() -> bool:
    return shutil.which("ssh-keygen") is not None


def _run(args: list[str], data: bytes | None = None) -> subprocess.CompletedProcess[bytes] | None:
    try:
        return subprocess.run(["ssh-keygen", *args], input=data, capture_output=True, timeout=TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None


def public_key() -> str | None:
    """This machine's public key (``ssh-ed25519 AAAA…``), made the first time; ``None`` without ssh-keygen."""
    path = _key_path()
    if not os.path.exists(path):
        if not available():
            return None
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        made = _run(["-q", "-t", "ed25519", "-N", "", "-C", NAMESPACE, "-f", path])
        if made is None or made.returncode != 0:
            return None
    try:
        with open(f"{path}.pub", encoding="utf-8") as f:
            fields = f.read().split()
    except OSError:
        return None
    return " ".join(fields[:2]) if len(fields) >= 2 else None


def sign(payload: bytes) -> bytes | None:
    """An SSH signature of *payload* with this machine's key, or ``None`` if it can't be made."""
    if public_key() is None:
        return None
    done = _run(["-Y", "sign", "-f", _key_path(), "-n", NAMESPACE], payload)
    if done is None or done.returncode != 0 or b"BEGIN SSH SIGNATURE" not in done.stdout:
        return None
    return done.stdout


def verify(payload: bytes, signature: bytes, key: str) -> bool | None:
    """Whether *key* signed *payload*. ``None`` when this machine can't check (no ssh-keygen)."""
    if not available():
        return None
    if not key.startswith("ssh-ed25519 ") or "\n" in key or '"' in key:
        return False
    with tempfile.TemporaryDirectory(prefix="ensemble-verify-") as tmp:
        allowed = os.path.join(tmp, "allowed_signers")
        sig = os.path.join(tmp, "snapshot.sig")
        with open(allowed, "w", encoding="utf-8") as f:
            f.write(f'{PRINCIPAL} namespaces="{NAMESPACE}" {key}\n')
        with open(sig, "wb") as f:
            f.write(signature)
        done = _run(["-Y", "verify", "-f", allowed, "-I", PRINCIPAL, "-n", NAMESPACE, "-s", sig], payload)
    if done is None:
        return None
    return done.returncode == 0
