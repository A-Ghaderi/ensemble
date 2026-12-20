"""Domain errors raised by services.

They describe *what* went wrong in domain terms; only the API layer decides how that maps to HTTP.
Every message is safe to show to API clients and is written to be actionable.
"""

from __future__ import annotations


class EnsembleError(Exception):
    """Base class for expected, user-facing failures."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class InvalidInput(EnsembleError):
    """The request is well-formed but its values are not acceptable."""


class Unauthorized(EnsembleError):
    """No valid credentials for this project."""


class PermissionDenied(EnsembleError):
    """Authenticated, but not allowed to act on this resource."""


class NotFound(EnsembleError):
    """The referenced resource does not exist (in this project)."""


class Conflict(EnsembleError):
    """The action collides with existing state, e.g. someone else's exclusive claim."""


class RateLimited(EnsembleError):
    """Too many requests from one member; retry after :attr:`retry_after` seconds."""

    def __init__(self, detail: str, retry_after: float) -> None:
        super().__init__(detail)
        self.retry_after = retry_after


class Unavailable(EnsembleError):
    """A service the request depends on (GitHub, say) did not answer; retrying later may work."""
