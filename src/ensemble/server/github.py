"""The GitHub side of the Ensemble GitHub App: webhook signatures, App authentication and the REST calls.

:class:`GitHubGateway` is what the services depend on; :class:`GitHubApp` implements it over the REST
API with stdlib HTTP, authenticating as the App (an RS256 JWT, signed with ``cryptography`` from the
``github`` extra) and then as each installation (short-lived tokens, cached). Tests substitute a fake.

Configuration (all required to enable the integration):

* ``ENSEMBLE_GITHUB_APP_ID``: the App's id;
* ``ENSEMBLE_GITHUB_PRIVATE_KEY`` (PEM text) or ``ENSEMBLE_GITHUB_PRIVATE_KEY_PATH``;
* ``ENSEMBLE_GITHUB_WEBHOOK_SECRET``: the secret set on the App's webhook;
* ``ENSEMBLE_GITHUB_API``: API base URL, for GitHub Enterprise Server (default ``https://api.github.com``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Protocol

from .. import __version__

log = logging.getLogger("ensemble.github")

DEFAULT_API: Final = "https://api.github.com"
API_VERSION: Final = "2022-11-28"
TIMEOUT: Final = 10.0
JSON = dict[str, Any]


class GitHubError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"GitHub API {status}: {detail}")
        self.status = status


class GitHubGateway(Protocol):
    """The GitHub operations pull-request review needs (per installation of the App)."""

    def compare(self, installation_id: int, repo: str, base: str, head: str) -> JSON:
        """``GET /repos/{repo}/compare/{base}...{head}``: ``merge_base_commit`` and ``files``."""
        ...

    def blob_ids(self, installation_id: int, repo: str, commit: str, paths: list[str]) -> dict[str, str]:
        """Blob id of each path at *commit* (paths absent there are omitted)."""
        ...

    def create_check_run(self, installation_id: int, repo: str, body: JSON) -> int: ...

    def update_check_run(self, installation_id: int, repo: str, check_run_id: int, body: JSON) -> None: ...

    def create_comment(self, installation_id: int, repo: str, number: int, body: str) -> int: ...

    def update_comment(self, installation_id: int, repo: str, comment_id: int, body: str) -> None: ...


def verify_signature(secret: str, body: bytes, header: str | None) -> bool:
    """Check ``X-Hub-Signature-256`` (HMAC-SHA256 of the raw body) in constant time."""
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def app_jwt(app_id: str, private_key_pem: str, now: float | None = None) -> str:
    """The App's own credential: a JWT valid for 9 minutes (GitHub allows 10), backdated for clock skew."""
    from cryptography.hazmat.primitives import hashes, serialization  # noqa: PLC0415 (optional extra)
    from cryptography.hazmat.primitives.asymmetric import padding, rsa  # noqa: PLC0415

    issued = int(now if now is not None else time.time()) - 60
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = _b64(json.dumps({"iat": issued, "exp": issued + 600, "iss": app_id}, separators=(",", ":")).encode())
    key = serialization.load_pem_private_key(private_key_pem.encode(), password=None)
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("the GitHub App private key must be an RSA key")
    signature = key.sign(f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{claims}.{_b64(signature)}"


@dataclass
class _Token:
    value: str
    expires: float


class GitHubApp:
    """:class:`GitHubGateway` over the REST API."""

    def __init__(self, app_id: str, private_key_pem: str, api_url: str = DEFAULT_API) -> None:
        self.app_id = app_id
        self.private_key_pem = private_key_pem
        self.api_url = api_url.rstrip("/")
        self._tokens: dict[int, _Token] = {}
        self._trees: dict[tuple[str, str], dict[str, str]] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> GitHubApp | None:
        """The App configured by ``ENSEMBLE_GITHUB_*`` variables, or ``None`` when not configured."""
        app_id = env.get("ENSEMBLE_GITHUB_APP_ID", "").strip()
        key = env.get("ENSEMBLE_GITHUB_PRIVATE_KEY", "")
        key_path = env.get("ENSEMBLE_GITHUB_PRIVATE_KEY_PATH", "")
        if not key and key_path:
            with open(key_path, encoding="utf-8") as f:
                key = f.read()
        if not (app_id and key):
            return None
        return cls(app_id, key, env.get("ENSEMBLE_GITHUB_API", DEFAULT_API))

    # ------------------------------------------------------------------ transport
    def _request(self, method: str, path: str, token: str, body: JSON | None = None) -> Any:
        url = path if path.startswith("http") else self.api_url + path
        if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            raise GitHubError(0, f"bad URL {url!r}")
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": f"ensemble/{__version__}",
            "X-GitHub-Api-Version": API_VERSION,
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310 (http(s) only)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
                raw = response.read()
        except urllib.error.HTTPError as error:
            raise GitHubError(error.code, error.read(500).decode(errors="replace")) from None
        except OSError as error:
            raise GitHubError(0, str(error)) from None
        return json.loads(raw) if raw else None

    def _token(self, installation_id: int) -> str:
        with self._lock:
            cached = self._tokens.get(installation_id)
            if cached and cached.expires - 60 > time.time():
                return cached.value
        jwt = app_jwt(self.app_id, self.private_key_pem)
        out = self._request("POST", f"/app/installations/{installation_id}/access_tokens", jwt, {})
        token = str(out["token"])
        expires = time.time() + 3000  # GitHub issues them for an hour
        with self._lock:
            self._tokens[installation_id] = _Token(token, expires)
        return token

    def _call(self, installation_id: int, method: str, path: str, body: JSON | None = None) -> Any:
        return self._request(method, path, self._token(installation_id), body)

    # ------------------------------------------------------------------ GitHubGateway
    def compare(self, installation_id: int, repo: str, base: str, head: str) -> JSON:
        quoted = f"{urllib.parse.quote(base, safe='')}...{urllib.parse.quote(head, safe='')}"
        result = self._call(installation_id, "GET", f"/repos/{repo}/compare/{quoted}?per_page=300")
        return result if isinstance(result, dict) else {}

    def blob_ids(self, installation_id: int, repo: str, commit: str, paths: list[str]) -> dict[str, str]:
        key = (repo, commit)
        with self._lock:
            tree = self._trees.get(key)
        if tree is None:
            out = self._call(installation_id, "GET", f"/repos/{repo}/git/trees/{commit}?recursive=1")
            tree = {e["path"]: e["sha"] for e in out.get("tree", []) if e.get("type") == "blob"}
            with self._lock:
                if len(self._trees) > 64:
                    self._trees.clear()
                self._trees[key] = tree
        return {p: tree[p] for p in paths if p in tree}

    def create_check_run(self, installation_id: int, repo: str, body: JSON) -> int:
        return int(self._call(installation_id, "POST", f"/repos/{repo}/check-runs", body)["id"])

    def update_check_run(self, installation_id: int, repo: str, check_run_id: int, body: JSON) -> None:
        self._call(installation_id, "PATCH", f"/repos/{repo}/check-runs/{check_run_id}", body)

    def create_comment(self, installation_id: int, repo: str, number: int, body: str) -> int:
        out = self._call(installation_id, "POST", f"/repos/{repo}/issues/{number}/comments", {"body": body})
        return int(out["id"])

    def update_comment(self, installation_id: int, repo: str, comment_id: int, body: str) -> None:
        self._call(installation_id, "PATCH", f"/repos/{repo}/issues/comments/{comment_id}", {"body": body})
