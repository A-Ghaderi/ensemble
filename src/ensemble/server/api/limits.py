"""Per-member rate limits (token buckets, in memory, per server process).

One member's runaway script, or a stolen token, must not be able to flood the server or the whole
team's inboxes. Limits are generous for real use: hooks make a few requests per agent tool call,
and the daemon batches the rest. Over the limit, requests get 429 with ``Retry-After``. The daemon's
outbox retries those, and hooks fail open as for any other error.
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from ..errors import RateLimited

DEFAULT_PER_SECOND: Final = 30.0
DEFAULT_BURST: Final = 600.0
MESSAGES_PER_MINUTE: Final = 30.0
MESSAGE_BURST: Final = 10.0


@dataclass(frozen=True)
class Rate:
    per_second: float
    burst: float


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic, max_keys: int = 100_000) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, updated)
        self._max_keys = max_keys

    def take(self, key: str, rate: Rate, what: str = "requests", cost: float = 1.0) -> None:
        """Spend *cost* from *key*'s bucket, or raise :class:`RateLimited` saying when to retry."""
        if rate.per_second <= 0:
            return  # disabled
        now = self._clock()
        with self._lock:
            tokens, updated = self._buckets.get(key, (rate.burst, now))
            tokens = min(rate.burst, tokens + (now - updated) * rate.per_second)
            if tokens < cost:
                self._buckets[key] = (tokens, now)
                wait = (cost - tokens) / rate.per_second
                raise RateLimited(f"too many {what}; retry in {math.ceil(wait)} s", retry_after=wait)
            if len(self._buckets) >= self._max_keys and key not in self._buckets:
                self._buckets.clear()  # bounded memory: forgetting buckets only ever lets requests through
            self._buckets[key] = (tokens - cost, now)

    def check(self, key: str, rate: Rate, what: str = "requests") -> None:
        """Raise :class:`RateLimited` if *key*'s bucket is empty, without spending from it."""
        if rate.per_second <= 0:
            return
        now = self._clock()
        with self._lock:
            tokens, updated = self._buckets.get(key, (rate.burst, now))
        tokens = min(rate.burst, tokens + (now - updated) * rate.per_second)
        if tokens < 1:
            wait = (1 - tokens) / rate.per_second
            raise RateLimited(f"too many {what}; retry in {math.ceil(wait)} s", retry_after=wait)


def request_rate() -> Rate:
    """``ENSEMBLE_RATE_LIMIT``: sustained requests per second per member (burst is 20x); ``0`` disables."""
    raw = os.environ.get("ENSEMBLE_RATE_LIMIT", "")
    try:
        per_second = float(raw) if raw else DEFAULT_PER_SECOND
    except ValueError:
        per_second = DEFAULT_PER_SECOND
    return Rate(per_second, DEFAULT_BURST if not raw else per_second * 20)


MESSAGE_RATE: Final = Rate(MESSAGES_PER_MINUTE / 60, MESSAGE_BURST)
JOIN_FAILURES: Final = Rate(10 / 60, 20.0)
"""Wrong join codes per project: 20 at once, then 10 a minute."""
