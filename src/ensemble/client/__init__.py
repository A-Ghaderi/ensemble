"""Client side of Ensemble: local configuration, the HTTP API client and git helpers (stdlib only).

Names are resolved lazily (PEP 562): hooks on the daemon fast path need only :mod:`.config`, and
importing the HTTP client (``urllib``/``http.client``) would roughly double their start-up time.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .api import Client
    from .config import (
        Config,
        config_home,
        cred_key,
        credentials_path,
        load_config,
        load_credentials,
        save_credentials,
    )
    from .errors import ApiError, Unreachable

_EXPORTS = {
    "ApiError": "errors",
    "Client": "api",
    "Unreachable": "errors",
    "Config": "config",
    "config_home": "config",
    "cred_key": "config",
    "credentials_path": "config",
    "load_config": "config",
    "load_credentials": "config",
    "save_credentials": "config",
}

__all__ = [
    "ApiError",
    "Client",
    "Config",
    "Unreachable",
    "config_home",
    "cred_key",
    "credentials_path",
    "load_config",
    "load_credentials",
    "save_credentials",
]


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value
