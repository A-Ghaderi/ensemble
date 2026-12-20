"""GitHub's OAuth device flow (RFC 8628): a user token for ``ensemble login``, with no secret and no
browser redirect. The token is handed to the Ensemble server once to prove who you are; it is never stored."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from .errors import ApiError

GRANT: Final = "urn:ietf:params:oauth:grant-type:device_code"
TIMEOUT: Final = 15.0


@dataclass(frozen=True)
class DeviceCode:
    device_code: str
    user_code: str
    verification_uri: str
    interval: float
    expires_in: float


def _post(url: str, form: dict[str, str]) -> dict[str, Any]:
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ApiError(0, f"bad GitHub URL {url!r}")
    request = urllib.request.Request(  # noqa: S310 (http(s) only)
        url,
        data=urllib.parse.urlencode(form).encode(),
        headers={"Accept": "application/json", "User-Agent": "ensemble-login"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
            data = json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        raise ApiError(error.code, f"GitHub: {error.read(300).decode(errors='replace')}") from None
    except OSError as error:
        raise ApiError(0, f"cannot reach GitHub ({error})") from None
    if not isinstance(data, dict):
        raise ApiError(0, "unexpected answer from GitHub")
    return data


def start(web_url: str, client_id: str, scope: str = "") -> DeviceCode:
    data = _post(f"{web_url}/login/device/code", {"client_id": client_id, "scope": scope})
    if "device_code" not in data:
        raise ApiError(0, f"GitHub refused the login: {data.get('error_description') or data.get('error') or data}")
    return DeviceCode(
        str(data["device_code"]),
        str(data["user_code"]),
        str(data["verification_uri"]),
        float(data.get("interval", 5)),
        float(data.get("expires_in", 900)),
    )


def wait_for_token(
    web_url: str,
    client_id: str,
    code: DeviceCode,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """Poll until the user approves (the token), declines or the code expires (:class:`ApiError`)."""
    interval = code.interval
    deadline = clock() + code.expires_in
    while clock() < deadline:
        sleep(interval)
        data = _post(
            f"{web_url}/login/oauth/access_token",
            {"client_id": client_id, "device_code": code.device_code, "grant_type": GRANT},
        )
        if data.get("access_token"):
            return str(data["access_token"])
        error = data.get("error")
        if error == "authorization_pending":
            continue
        if error == "slow_down":
            interval = float(data.get("interval") or interval + 5)
            continue
        if error == "access_denied":
            raise ApiError(0, "you declined the login on GitHub")
        if error == "expired_token":
            break
        raise ApiError(0, f"GitHub login failed: {data.get('error_description') or error}")
    raise ApiError(0, "the login code expired before it was approved; run `ensemble login` again")
