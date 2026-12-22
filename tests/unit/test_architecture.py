"""Dependency rules from CONTRIBUTING.md, enforced.

* Client-side code (hooks run on every agent tool call) imports only the standard library and
  other client-side modules, so it starts fast and never breaks on a missing dependency.
* Nothing outside ``ensemble.server`` imports the server.
* Inside the server, layers point one way: api → services → storage. SQL lives only in storage.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "ensemble"

CLIENT_SIDE = (
    "compat",
    "domain",
    "humanize",
    "locks",
    "paths",
    "redact",
    "untrusted",
    "client",
    "codeintel",
    "daemon",
    "integrations/claude_code",
)
"""Modules that hooks (and the local daemon) load. The MCP server and CLI may use third-party packages."""

STDLIB = set(sys.stdlib_module_names) | {"__future__"}


def _module_name(path: Path) -> str:
    parts = path.relative_to(SRC.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _imports(path: Path) -> set[str]:
    """Absolute names of everything *path* imports (relative imports resolved)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    package = _module_name(path).split(".")
    if path.name != "__init__.py":
        package = package[:-1]
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - (node.level - 1)]
                module = ".".join([*base, node.module] if node.module else base)
            else:
                module = node.module or ""
            found.add(module)
            # `from . import x` may import a submodule
            found.update(f"{module}.{alias.name}" for alias in node.names)
    return found


def _files(*roots: str) -> list[Path]:
    out: list[Path] = []
    for root in roots:
        target = SRC / root
        out += [target.with_suffix(".py")] if target.with_suffix(".py").exists() else sorted(target.rglob("*.py"))
    return out


def _internal_module_exists(name: str) -> bool:
    rel = Path(*name.split(".")[1:])
    return (SRC / rel).with_suffix(".py").exists() or (SRC / rel / "__init__.py").exists()


@pytest.mark.parametrize("path", _files(*CLIENT_SIDE), ids=lambda p: str(p.relative_to(SRC)))
def test_client_side_is_stdlib_only(path: Path) -> None:
    allowed = [f"ensemble.{m.replace('/', '.')}" for m in CLIENT_SIDE]
    for name in _imports(path):
        top = name.split(".")[0]
        if top == "ensemble":
            if name == "ensemble" or not _internal_module_exists(name):
                continue  # the package root (version), or `from ..x import Name` where Name isn't a module
            assert any(name == a or name.startswith(a + ".") for a in allowed), (
                f"{path.relative_to(SRC)} imports {name}, which hooks must not load"
            )
        else:
            assert top in STDLIB, f"{path.relative_to(SRC)} imports third-party module {name}"


@pytest.mark.parametrize(
    "path",
    [p for p in SRC.rglob("*.py") if "server" not in p.relative_to(SRC).parts],
    ids=lambda p: str(p.relative_to(SRC)),
)
def test_only_the_server_imports_the_server(path: Path) -> None:
    server_imports = {n for n in _imports(path) if n.startswith("ensemble.server")}
    if path.relative_to(SRC).parts[0] == "cli":
        # `ensemble serve` starts the app; that one entry point is the CLI's only server dependency.
        server_imports -= {"ensemble.server.app", "ensemble.server.app.create_app"}
    assert not server_imports, f"{path.relative_to(SRC)} imports {sorted(server_imports)}"


LAYERS = {"storage": 0, "services": 1, "api": 2}


@pytest.mark.parametrize("path", sorted((SRC / "server").rglob("*.py")), ids=lambda p: str(p.relative_to(SRC)))
def test_server_layers_point_down(path: Path) -> None:
    parts = path.relative_to(SRC / "server").parts
    own = LAYERS.get(parts[0]) if len(parts) > 1 else None
    if own is None:
        return
    for name in _imports(path):
        segments = name.split(".")
        if segments[:2] != ["ensemble", "server"] or len(segments) < 3 or segments[2] not in LAYERS:
            continue
        assert LAYERS[segments[2]] <= own, f"{path.relative_to(SRC)} ({parts[0]}) imports upward: {name}"


SQL_KEYWORDS = ("SELECT ", "INSERT INTO", "UPDATE ", "DELETE FROM")


@pytest.mark.parametrize(
    "path",
    [p for p in sorted((SRC / "server").rglob("*.py")) if "storage" not in p.parts],
    ids=lambda p: str(p.relative_to(SRC)),
)
def test_sql_lives_in_storage(path: Path) -> None:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert not node.value.lstrip().upper().startswith(SQL_KEYWORDS), (
                f"{path.relative_to(SRC)} contains SQL; move it into server/storage/repositories.py"
            )


def test_quick_hook_path_loads_no_http_client(tmp_path, monkeypatch):
    """``PostToolUse`` for non-edit tools runs on every tool call: it must not even import the HTTP stack."""
    import json
    import subprocess

    probe = (
        "import io, sys\n"
        "from ensemble.cli import main\n"
        "sys.stdin = io.StringIO(sys.argv[1])\n"
        "main(['hook', 'post-tool-use'])\n"
        "heavy = sorted(m for m in ('urllib.request', 'http.client', 'ensemble.client.api', 'argparse',"
        " 'ensemble.integrations.claude_code.hooks', 'ensemble.codeintel',"
        " 'dataclasses', 'pathlib', 'tempfile', 'subprocess') if m in sys.modules)\n"
        "print(','.join(heavy))\n"
    )
    import os

    from ensemble.client.config import Config
    from ensemble.integrations.claude_code.sessions import SessionCache

    env = {
        **os.environ,
        "XDG_CONFIG_HOME": str(tmp_path / "home"),
        "ENSEMBLE_SERVER": "http://127.0.0.1:9",
        "ENSEMBLE_PROJECT": "p1",
        "ENSEMBLE_TOKEN": "t",
        "ENSEMBLE_DAEMON": "on",
        "ENSEMBLE_RUNTIME_DIR": str(tmp_path / "rt"),
    }
    (tmp_path / ".git").mkdir()  # a repo root, so the daemon link has a checkout to look for
    monkeypatch.setenv("XDG_CONFIG_HOME", env["XDG_CONFIG_HOME"])
    # a session the quick path can find (it then asks the checkout's daemon, absent here)
    SessionCache(Config(server="http://127.0.0.1:9", project_id="p1"), "s").store("ses_1")
    payload = json.dumps({"tool_name": "Bash", "cwd": str(tmp_path), "session_id": "s"})
    probe = probe.replace("print(", "assert 'ensemble.daemon.protocol' in sys.modules\nprint(")
    result = subprocess.run(
        [sys.executable, "-c", probe, payload], capture_output=True, text=True, check=True, cwd=tmp_path, env=env
    )
    assert result.stdout.strip() == "", f"quick hook path imported: {result.stdout.strip()}"
