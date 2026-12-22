"""A non-blocking lock on an open file, on POSIX and Windows alike (stdlib only).

POSIX uses ``flock`` (shared or exclusive); Windows uses ``msvcrt.locking`` on the file's first byte,
which is always exclusive. Closing the file releases the lock on both.
"""

from __future__ import annotations

import os
import sys


def try_lock(fd: int, shared: bool = False) -> bool:
    """Take the lock on *fd* without waiting; ``False`` if someone else holds it."""
    if sys.platform == "win32":
        import msvcrt  # noqa: PLC0415 (Windows only)

        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined,unused-ignore]
        except OSError:
            return False
        return True
    import fcntl  # noqa: PLC0415 (POSIX only)

    try:
        fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
    except OSError:
        return False
    return True
