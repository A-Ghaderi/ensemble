"""Run the local server as a login service, so it survives reboots: launchd on macOS, systemd on Linux.

``ensemble up --service`` installs it; ``ensemble down`` removes it. The service runs the same command
``ensemble up`` would start by hand, with the admin token read from its file (never written into the
service definition) and the settings ``up`` remembered (:mod:`ensemble.cli.localconf`).
"""

from __future__ import annotations

import os
import plistlib
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

LABEL = "dev.ensemble.server"
SYSTEMD_UNIT = "ensemble-server.service"
BOOTSTRAP_TRIES = 10

Runner = Callable[[Sequence[str]], int]


def _run(cmd: Sequence[str]) -> int:
    return subprocess.run(
        list(cmd), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    ).returncode


@dataclass(frozen=True)
class ServiceSpec:
    platform: str
    """``launchd`` or ``systemd``."""
    path: str
    content: bytes


def supported() -> str | None:
    """``launchd``, ``systemd`` or ``None`` on this machine."""
    name: str = sys.platform  # a plain str, so mypy keeps every branch (it narrows sys.platform)
    if name == "darwin":
        return "launchd"
    if name.startswith("linux"):
        return "systemd"
    return None


def command(python: str, port: int, data: str) -> list[str]:
    return [
        python,
        "-m",
        "ensemble",
        "serve",
        "--port",
        str(port),
        "--db",
        os.path.join(data, "server.db"),
        "--admin-token-file",
        os.path.join(data, "admin_token"),
        "--log-level",
        "warning",
    ]


def spec(platform: str, python: str, port: int, data: str, env: dict[str, str]) -> ServiceSpec:
    """The service definition for *platform*: what ``ensemble up`` would run, restarted when it dies."""
    argv = command(python, port, data)
    log = os.path.join(data, "server.log")
    home = os.path.expanduser("~")
    if platform == "launchd":
        plist = {
            "Label": LABEL,
            "ProgramArguments": argv,
            "EnvironmentVariables": env,
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 5,
            "StandardOutPath": log,
            "StandardErrorPath": log,
            "ProcessType": "Background",
        }
        path = os.path.join(home, "Library", "LaunchAgents", f"{LABEL}.plist")
        return ServiceSpec("launchd", path, plistlib.dumps(plist))
    lines = [
        "[Unit]",
        "Description=Ensemble coordination server (local)",
        "After=network.target",
        "",
        "[Service]",
        *(f"Environment={shlex.quote(f'{k}={v}')}" for k, v in sorted(env.items())),
        f"ExecStart={shlex.join(argv)}",
        f"StandardOutput=append:{log}",
        f"StandardError=append:{log}",
        "Restart=always",
        "RestartSec=2",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ]
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return ServiceSpec("systemd", os.path.join(config, "systemd", "user", SYSTEMD_UNIT), "\n".join(lines).encode())


def installed(platform: str | None = None) -> str | None:
    """The path of the installed service definition, if there is one."""
    platform = platform or supported()
    if platform is None:
        return None
    path = spec(platform, sys.executable, 0, "", {}).path
    return path if os.path.exists(path) else None


def _uid() -> int:
    return os.getuid() if hasattr(os, "getuid") else 0


def install(s: ServiceSpec, run: Runner = _run) -> None:
    """Write *s* and (re)start it."""
    os.makedirs(os.path.dirname(s.path), exist_ok=True)
    with open(s.path, "wb") as f:
        f.write(s.content)
    if s.platform == "launchd":
        domain = f"gui/{_uid()}"
        run(["launchctl", "bootout", f"{domain}/{LABEL}"])  # an older definition, if loaded
        for attempt in range(BOOTSTRAP_TRIES):  # bootout finishes asynchronously: retry while it does
            if run(["launchctl", "bootstrap", domain, s.path]) == 0:
                break
            if attempt + 1 < BOOTSTRAP_TRIES:
                time.sleep(0.5)
        else:
            raise OSError(f"launchctl could not load {s.path}")
    else:
        run(["systemctl", "--user", "daemon-reload"])
        if run(["systemctl", "--user", "enable", "--now", SYSTEMD_UNIT]) != 0:
            raise OSError(f"systemctl --user could not start {SYSTEMD_UNIT}")


def restart(platform: str, run: Runner = _run) -> bool:
    if platform == "launchd":
        return run(["launchctl", "kickstart", "-k", f"gui/{_uid()}/{LABEL}"]) == 0
    return run(["systemctl", "--user", "restart", SYSTEMD_UNIT]) == 0


def uninstall(platform: str, run: Runner = _run) -> bool:
    """Stop and remove the service; ``False`` if none was installed."""
    path = installed(platform)
    if path is None:
        return False
    if platform == "launchd":
        run(["launchctl", "bootout", f"gui/{_uid()}/{LABEL}"])
    else:
        run(["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT])
    os.remove(path)
    if platform == "systemd":
        run(["systemctl", "--user", "daemon-reload"])
    return True
