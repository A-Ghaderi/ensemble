"""Request dependencies: the service, the authenticated member, and the server admin."""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import Depends, Header, Request

from ..errors import Unauthorized
from ..records import MemberRecord
from ..services import Ensemble
from .limits import RateLimiter


def bearer_token(authorization: str | None) -> str:
    """The token from an ``Authorization: Bearer …`` header, or ``""``."""
    if not authorization or not authorization.lower().startswith("bearer "):
        return ""
    return authorization[len("bearer ") :].strip()


def get_ensemble(request: Request) -> Ensemble:
    ensemble: Ensemble = request.app.state.ensemble
    return ensemble


EnsembleDep = Annotated[Ensemble, Depends(get_ensemble)]
AuthorizationHeader = Annotated[str | None, Header()]


def current_member(
    pid: str, request: Request, ensemble: EnsembleDep, authorization: AuthorizationHeader = None
) -> MemberRecord:
    member = ensemble.projects.authenticate(pid, bearer_token(authorization))
    limiter(request).take(f"member:{member['id']}", request.app.state.request_rate)
    return member


def limiter(request: Request) -> RateLimiter:
    limits: RateLimiter = request.app.state.limits
    return limits


def require_admin(request: Request, authorization: AuthorizationHeader = None) -> None:
    """Server-level admin (creating projects, rotating join codes), separate from project admins."""
    expected: str = request.app.state.admin_token
    if not hmac.compare_digest(bearer_token(authorization), expected):
        raise Unauthorized("admin token required")


MemberDep = Annotated[MemberRecord, Depends(current_member)]
