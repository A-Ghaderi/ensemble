"""Work the daemon sends to the server in the background, retried with backoff (stdlib only).

Hooks never wait for these: marking notes delivered, recording an editor's edit, reporting the
workspace. A task keyed like an earlier queued one replaces it (only the newest workspace report
matters). Client errors (4xx) are dropped: retrying would not change the answer.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Final

from ..client import ApiError, Unreachable

MAX_QUEUE: Final = 500
MAX_ATTEMPTS: Final = 8
BACKOFF: Final = (0.5, 1, 2, 5, 10, 30, 60, 120)

log = logging.getLogger("ensemble.daemon")

Task = Callable[[], object]


class Outbox:
    def __init__(self, sleep: Callable[[float], None] = time.sleep) -> None:
        self._tasks: OrderedDict[str, tuple[Task, int]] = OrderedDict()
        self._cond = threading.Condition()
        self._closed = False
        self._sleep = sleep
        self._seq = 0
        self._sending = 0  # the task being sent (or waiting to retry): still work not done
        self.sent = 0
        self.failed = 0

    def put(self, task: Task, key: str | None = None) -> None:
        with self._cond:
            if key is None:
                self._seq += 1
                key = f"#{self._seq}"
            self._tasks.pop(key, None)
            self._tasks[key] = (task, 0)
            while len(self._tasks) > MAX_QUEUE:
                self._tasks.popitem(last=False)
                self.failed += 1
            self._cond.notify()

    def __len__(self) -> int:
        """Work not yet done: queued tasks, and the one being sent until its call returns."""
        with self._cond:
            return len(self._tasks) + self._sending

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def drain(self, timeout: float) -> None:
        """Wait up to *timeout* seconds for queued work to be sent (on shutdown)."""
        deadline = time.monotonic() + timeout
        while len(self) and time.monotonic() < deadline:
            time.sleep(0.05)

    def run(self) -> None:
        """Worker loop (one thread)."""
        while True:
            with self._cond:
                while not self._tasks and not self._closed:
                    self._cond.wait()
                if not self._tasks:
                    return
                key, (task, attempts) = self._tasks.popitem(last=False)
                self._sending = 1
            try:
                self._send(key, task, attempts)
            finally:
                with self._cond:
                    self._sending = 0

    def _send(self, key: str, task: Task, attempts: int) -> None:
        try:
            task()
            self.sent += 1
        except Unreachable as error:
            self._retry(key, task, attempts, error)
        except ApiError as error:
            if error.status >= 500 or error.status == 429:
                self._retry(key, task, attempts, error)
            else:
                self.failed += 1
                log.warning("dropped %s: %s", key, error)
        except Exception:
            self.failed += 1
            log.exception("task %s failed", key)

    def _retry(self, key: str, task: Task, attempts: int, error: Exception) -> None:
        if attempts + 1 >= MAX_ATTEMPTS:
            self.failed += 1
            log.warning("gave up on %s after %d attempts: %s", key, attempts + 1, error)
            return
        delay = BACKOFF[min(attempts, len(BACKOFF) - 1)]
        log.info("retrying %s in %ss: %s", key, delay, error)
        self._sleep(delay)
        with self._cond:
            if key not in self._tasks:  # a newer task with this key supersedes the failed one
                self._tasks[key] = (task, attempts + 1)
                self._tasks.move_to_end(key, last=False)
