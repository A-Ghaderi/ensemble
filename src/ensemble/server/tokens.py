"""Identifiers and secrets.

Ids are prefixed by kind (``prj_``, ``mem_``, ``ses_``, ``int_``, ``clm_``, ``dec_``, ``wsp_``) so they are
recognisable in logs and payloads. Member tokens and join codes are only ever stored as SHA-256
hashes and compared in constant time.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Literal

IdKind = Literal["prj", "mem", "ses", "int", "clm", "dec", "wsp"]
TOKEN_PREFIX = "ens_"  # noqa: S105 (a prefix, not a secret)


def new_id(kind: IdKind) -> str:
    return f"{kind}_{secrets.token_hex(8)}"


def new_token() -> str:
    """A member's API token (shown once, at join time)."""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def new_join_code() -> str:
    """Short, dictation-friendly code such as ``3f9a-07c2-b1de``."""
    return "-".join(secrets.token_hex(2) for _ in range(3))


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def secret_matches(secret: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_secret(secret), stored_hash)
