"""``POST /api/v1/github/webhook``: where GitHub delivers the Ensemble App's events.

Deliveries are authenticated by their HMAC signature (the App's webhook secret), not by an Ensemble
token. The response is immediate; reviewing a pull request (several GitHub API calls) happens after.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, Request

from ..errors import NotFound, Unauthorized
from ..github import verify_signature
from .deps import EnsembleDep

router = APIRouter(prefix="/api/v1/github", tags=["github"])


@router.post("/webhook")
async def webhook(
    request: Request,
    ensemble: EnsembleDep,
    background: BackgroundTasks,
    x_github_event: str = Header(default=""),
    x_hub_signature_256: str | None = Header(default=None),
) -> dict[str, Any]:
    secret: str = getattr(request.app.state, "github_webhook_secret", "") or ""
    if not secret or not ensemble.github.enabled:
        raise NotFound("the GitHub integration is not configured on this server")
    body = await request.body()
    if not verify_signature(secret, body, x_hub_signature_256):
        raise Unauthorized("bad webhook signature")
    if x_github_event == "ping":
        return {"ok": True, "pong": True}
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        return {"ok": True, "ignored": "not a JSON object"}
    targets = ensemble.github.on_event(x_github_event, payload)
    for project_id, repo, number in targets:
        background.add_task(ensemble.github.evaluate, project_id, repo, number)
    return {"ok": True, "evaluating": [f"{repo}#{number}" for _, repo, number in targets]}
