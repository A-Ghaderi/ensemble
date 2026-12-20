"""GitHub as an identity provider: who a user token belongs to, and whether they may push to a repo.

``ensemble login`` gets a user token through GitHub's device flow with Ensemble's OAuth App (only its
public client id is needed: the device flow has no secret). The server asks GitHub who the token
belongs to, checks the project lets them in, and forgets the token.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from .. import __version__
from .github import API_VERSION, DEFAULT_API, GitHubError

DEFAULT_WEB: Final = "https://github.com"
TIMEOUT: Final = 10.0


@dataclass(frozen=True)
class GitHubUser:
    id: int
    login: str


class GitHubUsers:
    def __init__(self, client_id: str, api_url: str = DEFAULT_API, web_url: str = DEFAULT_WEB) -> None:
        self.client_id = client_id
        self.api_url = api_url.rstrip("/")
        self.web_url = web_url.rstrip("/")

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> GitHubUsers | None:
        """Configured by ``ENSEMBLE_GITHUB_CLIENT_ID`` (an OAuth App with device flow enabled)."""
        client_id = env.get("ENSEMBLE_GITHUB_CLIENT_ID", "").strip()
        if not client_id:
            return None
        return cls(client_id, env.get("ENSEMBLE_GITHUB_API", DEFAULT_API), env.get("ENSEMBLE_GITHUB_WEB", DEFAULT_WEB))

    def _get(self, path: str, token: str) -> Any:
        url = self.api_url + path
        if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            raise GitHubError(0, f"bad URL {url!r}")
        request = urllib.request.Request(  # noqa: S310 (http(s) only)
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "User-Agent": f"ensemble/{__version__}",
                "X-GitHub-Api-Version": API_VERSION,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            raise GitHubError(error.code, error.read(300).decode(errors="replace")) from None
        except OSError as error:
            raise GitHubError(0, str(error)) from None

    def user(self, token: str) -> GitHubUser:
        data = self._get("/user", token)
        if not isinstance(data, dict) or not isinstance(data.get("id"), int) or not isinstance(data.get("login"), str):
            raise GitHubError(502, "unexpected /user response")
        return GitHubUser(data["id"], data["login"])

    def can_push(self, token: str, repo: str) -> bool:
        """Whether the token's user may push to *repo* (a private repo they can't see counts as no)."""
        try:
            data = self._get(f"/repos/{repo}", token)
        except GitHubError as error:
            if error.status in (403, 404):
                return False
            raise
        permissions = data.get("permissions") if isinstance(data, dict) else None
        return bool(isinstance(permissions, dict) and (permissions.get("push") or permissions.get("admin")))
