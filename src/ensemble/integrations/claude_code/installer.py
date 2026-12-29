"""Wire Ensemble into a repo's Claude Code configuration: hooks in ``.claude/settings*.json``, MCP in ``.mcp.json``.

These files belong to the user and often hold other tools' settings, so every change is a merge:
only entries that are recognisably ours (a hook command containing :data:`HOOK_MARKER`, the
:data:`MCP_SERVER_NAME` server) are ever added or removed, and re-running is a no-op.

The merging is done by pure functions over JSON objects; :func:`install`, :func:`uninstall` and
:func:`inspect` are the only functions that touch the file system, and they return a report instead
of printing so any front end (the CLI today) decides how to present the outcome.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal, get_args

from .events import CLAUDE_EVENTS, PRE_EDIT_MATCHER, ClaudeEvent, HookEvent

JsonObject = dict[str, Any]

Scope = Literal["project", "local"]
"""``project``: ``.claude/settings.json`` (committed; a launcher finds each clone's own install);
``local``: ``.claude/settings.local.json`` (this clone only, runs this interpreter)."""
SCOPES: Final[tuple[Scope, ...]] = get_args(Scope)

SETTINGS_DIR: Final = ".claude"
SETTINGS_FILES: Final[Mapping[Scope, str]] = {"project": "settings.json", "local": "settings.local.json"}
MCP_FILE: Final = ".mcp.json"
MCP_SERVER_NAME: Final = "ensemble"
ALL_TOOLS: Final = "*"
HOOK_MARKER: Final = "ensemble hook"
MCP_INSTALL_HINT: Final = "pip install 'ensemble-agents[mcp]' (into the same install as the ensemble command)"
PYTHON_KEY: Final = "ensemble.python"
MCP_KEY: Final = "ensemble.mcp"
"""Set to ``false`` by ``ensemble up --no-mcp``: no agent in this clone gets Ensemble's MCP server, and the
agents use the CLI (``ensemble msg``, ``ensemble intent``) instead. Read by the installers and the hooks."""
"""Git config key (per clone, never committed) naming the interpreter Ensemble is installed in."""
PLUGIN_NAME: Final = "ensemble"
"""The Claude Code plugin (``plugins/ensemble``), installed as ``ensemble@<marketplace>``. When it is
enabled, its hooks replace a clone's own: see :func:`plugin_enabled`."""
STATUSLINE_MARKER: Final = "ensemble statusline"
StatusLineOutcome = Literal["installed", "kept"]
"""``kept``: the user already has their own status line, which we never replace."""
"""Substring identifying our hook commands (in both scopes' command forms)."""


@dataclass(frozen=True)
class HookSpec:
    event: HookEvent
    matcher: str | None
    """Tool-name regex for tool events; ``None`` fires on every occurrence."""
    timeout: int
    """Seconds Claude Code waits for the hook (the hook's own HTTP timeouts are shorter)."""

    @property
    def claude_event(self) -> ClaudeEvent:
        return CLAUDE_EVENTS[self.event]


HOOK_SPECS: Final[tuple[HookSpec, ...]] = (
    HookSpec("session-start", None, 10),
    HookSpec("user-prompt-submit", None, 10),
    HookSpec("pre-tool-use", PRE_EDIT_MATCHER, 5),  # shell commands too: `sed -i` and redirects edit files
    HookSpec("post-tool-use", ALL_TOOLS, 10),  # every tool: team updates reach the agent within one step
    HookSpec("stop", None, 10),
    HookSpec("session-end", None, 10),
)


class SettingsFileError(Exception):
    """A settings file exists but is not something we can safely merge into (the user must fix it)."""


# --------------------------------------------------------------------------- pure merging


def launcher(args: str) -> str:
    """A shell command running ``ensemble <args>`` from whatever install this clone uses.

    Committed files can't name a path on one machine, and ``ensemble`` is often not on PATH (installed
    in a venv that the shell starting Claude Code never activated). So: the interpreter this clone's
    ``ensemble install`` / ``join`` / ``up`` recorded in git config, else ``ensemble`` on PATH, else a
    visible error instead of a silent no-op.
    """
    return (
        f'p="$(git -C "${{CLAUDE_PROJECT_DIR:-$PWD}}" config --get {PYTHON_KEY} 2>/dev/null)"; '
        f'if [ -x "$p" ]; then exec "$p" -m ensemble {args}; fi; '
        f"if command -v ensemble >/dev/null 2>&1; then exec ensemble {args}; fi; "
        # a cloud session where the session-start set-up couldn't install it: stay out of the way
        '[ "$CLAUDE_CODE_REMOTE" = true ] && exit 0; '
        f'echo "Ensemble is not installed for this clone. Run: ensemble install (then: ensemble doctor)" >&2; exit 1'
    )


REPO_URL: Final = "https://github.com/A-Ghaderi/ensemble"
INSTALL_SPEC: Final = f"ensemble-agents[server,mcp] @ git+{REPO_URL}"
"""What a cloud session installs (``uv tool install``), at the latest release's tag; the published package
once there is one."""
CLOUD_START_TIMEOUT: Final = 60
"""Seconds for the committed session-start hook: in a cloud session it installs Ensemble and joins first."""


def cloud_start() -> str:
    """Shell run before the committed session-start hook. In a Claude Code cloud session (a fresh VM each
    time, measured 2026-12-23: uv in the image, installing takes about 3 s) it installs Ensemble when it's
    missing and runs ``ensemble up`` (joining a git-sync team under a cloud name), so the hook after it
    briefs the agent like on any other machine. Elsewhere it does nothing."""
    return (
        'if [ "$CLAUDE_CODE_REMOTE" = true ]; then '
        + _CLOUD_INSTALL
        + "command -v ensemble >/dev/null 2>&1 && ensemble up --agents none </dev/null >/dev/null 2>&1; "
        "fi; "
    )


_CLOUD_INSTALL: Final = (
    "command -v ensemble >/dev/null 2>&1 || "
    # the newest vX.Y.Z tag, never the main branch (as install.sh does)
    f"{{ v=\"$(git ls-remote --tags --refs --sort=-v:refname {REPO_URL} 'v*' </dev/null 2>/dev/null | "
    "grep -oE 'v[0-9]+[.][0-9]+[.][0-9]+$' | head -n 1)\"; "
    '[ -n "$v" ] && command -v uv >/dev/null 2>&1 && '
    f'uv tool install -q "{INSTALL_SPEC}@$v" </dev/null >/dev/null 2>&1; }}; '
)


def cloud_install() -> str:
    """Shell run before the MCP server starts: in a cloud session Claude Code may start it before the
    session-start hook installed Ensemble (measured: "Connection closed"), so it installs it too."""
    return f'if [ "$CLAUDE_CODE_REMOTE" = true ]; then {_CLOUD_INSTALL}fi; '


def interpreter() -> str:
    """This Python, in a form every shell reads: on Windows ``C:/…/python.exe`` (Git Bash, which runs
    Claude Code's hooks there, treats the backslashes of ``C:\\…`` as escapes; cmd accepts both)."""
    return sys.executable.replace("\\", "/") if sys.platform == "win32" else sys.executable


def hook_command(event: HookEvent, scope: Scope) -> str:
    if scope == "local":
        return f'"{interpreter()}" -m ensemble hook {event}'
    start = cloud_start() if event == "session-start" else ""
    return start + launcher(f"hook {event}")


def hook_timeout(spec: HookSpec, scope: Scope) -> int:
    return CLOUD_START_TIMEOUT if scope == "project" and spec.event == "session-start" else spec.timeout


def statusline_command(scope: Scope) -> str:
    if scope == "local":
        return f'"{interpreter()}" -m ensemble statusline'
    return launcher("statusline")


def is_ensemble_statusline(value: object) -> bool:
    return isinstance(value, Mapping) and STATUSLINE_MARKER in str(value.get("command", ""))


def with_statusline(settings: Mapping[str, Any], scope: Scope) -> tuple[JsonObject, StatusLineOutcome]:
    """*settings* showing Ensemble in Claude Code's status line, unless the user has their own there."""
    current = settings.get("statusLine")
    if current and not is_ensemble_statusline(current):
        return dict(settings), "kept"
    return {**settings, "statusLine": {"type": "command", "command": statusline_command(scope)}}, "installed"


def without_statusline(settings: Mapping[str, Any]) -> tuple[JsonObject, bool]:
    if not is_ensemble_statusline(settings.get("statusLine")):
        return dict(settings), False
    return {k: v for k, v in settings.items() if k != "statusLine"}, True


def mcp_entry(scope: Scope) -> JsonObject:
    """The MCP server entry. ``.mcp.json`` is usually committed, so it is portable in every scope: a local
    install must never rewrite a team's file with one machine's path."""
    return {"command": "sh", "args": ["-c", cloud_install() + launcher("mcp")]}


def is_ensemble_hook(hook: object) -> bool:
    return isinstance(hook, Mapping) and HOOK_MARKER in str(hook.get("command", ""))


def strip_hooks(settings: Mapping[str, Any]) -> tuple[JsonObject, int]:
    """*settings* without our hook entries, and how many were removed.

    Groups and events left empty are dropped; anything we don't recognise is kept verbatim.
    """
    result = dict(settings)
    hooks = settings.get("hooks")
    if not isinstance(hooks, Mapping):
        return result, 0
    removed = 0
    kept_events: JsonObject = {}
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            kept_events[event] = groups
            continue
        kept_groups: list[Any] = []
        for group in groups:
            if isinstance(group, Mapping) and isinstance(group.get("hooks"), list):
                kept = [h for h in group["hooks"] if not is_ensemble_hook(h)]
                removed += len(group["hooks"]) - len(kept)
                if not kept:
                    continue
                group = {**group, "hooks": kept}  # noqa: PLW2901 (rebuild the group without our hooks)
            kept_groups.append(group)
        if kept_groups:
            kept_events[event] = kept_groups
    if kept_events:
        result["hooks"] = kept_events
    else:
        del result["hooks"]
    return result, removed


def add_hooks(settings: Mapping[str, Any], scope: Scope) -> JsonObject:
    """*settings* with one hook group per :data:`HOOK_SPECS` entry appended (call :func:`strip_hooks` first)."""
    result = dict(settings)
    hooks: JsonObject = dict(result.get("hooks") or {})
    for spec in HOOK_SPECS:
        group: JsonObject = {} if spec.matcher is None else {"matcher": spec.matcher}
        command = hook_command(spec.event, scope)
        group["hooks"] = [{"type": "command", "command": command, "timeout": hook_timeout(spec, scope)}]
        existing = hooks.get(spec.claude_event)
        hooks[spec.claude_event] = [*(existing if isinstance(existing, list) else []), group]
    result["hooks"] = hooks
    return result


def installed_events(settings: Mapping[str, Any]) -> tuple[str, ...]:
    """Claude Code events in *settings* that run one of our hooks."""
    hooks = settings.get("hooks")
    if not isinstance(hooks, Mapping):
        return ()
    return tuple(
        event
        for event, groups in hooks.items()
        if isinstance(groups, list)
        and any(
            is_ensemble_hook(h)
            for g in groups
            if isinstance(g, Mapping) and isinstance(g.get("hooks"), list)
            for h in g["hooks"]
        )
    )


def _mcp_servers(mcp: Mapping[str, Any], path: str) -> JsonObject:
    servers = mcp.get("mcpServers", {})
    if not isinstance(servers, Mapping):
        raise SettingsFileError(f"{path}: 'mcpServers' must be a JSON object")
    return dict(servers)


def with_mcp_server(mcp: Mapping[str, Any], scope: Scope, path: str = MCP_FILE) -> JsonObject:
    return {**mcp, "mcpServers": {**_mcp_servers(mcp, path), MCP_SERVER_NAME: mcp_entry(scope)}}


def without_mcp_server(mcp: Mapping[str, Any], path: str = MCP_FILE) -> JsonObject | None:
    """*mcp* without our server, or ``None`` when nothing else would be left (delete the file)."""
    servers = _mcp_servers(mcp, path)
    servers.pop(MCP_SERVER_NAME, None)
    if not servers and set(mcp) <= {"mcpServers"}:
        return None
    return {**mcp, "mcpServers": servers}


# --------------------------------------------------------------------------- files


def settings_path(root: str, scope: Scope) -> str:
    return os.path.join(root, SETTINGS_DIR, SETTINGS_FILES[scope])


def mcp_path(root: str) -> str:
    return os.path.join(root, MCP_FILE)


def read_json_object(path: str) -> JsonObject:
    """The JSON object stored at *path* (``{}`` when the file does not exist)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except ValueError as e:
        raise SettingsFileError(f"{path} is not valid JSON ({e}); fix it and retry") from None
    if not isinstance(data, dict):
        raise SettingsFileError(f"{path} must contain a JSON object")
    return data


def write_json_object(path: str, data: Mapping[str, Any]) -> None:
    """Atomically replace *path* with *data* (pretty-printed, trailing newline)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


# --------------------------------------------------------------------------- operations


@dataclass(frozen=True)
class InstallReport:
    scope: Scope
    settings_path: str
    hooks_installed: int
    replaced_existing: bool
    """Our hooks were already in this file (an update rather than a fresh install)."""
    moved_from: str | None
    """The other scope's settings file, if our hooks were removed from it to avoid double-firing."""
    mcp_path: str
    mcp_changed: bool
    statusline: StatusLineOutcome | None = None
    """Set when a status line was requested."""
    plugin: bool = False
    """The Claude Code plugin is enabled and runs the hooks: none were written to the clone."""


@dataclass(frozen=True)
class UninstallReport:
    hooks_removed: tuple[tuple[str, int], ...]
    """``(settings path, hooks removed)`` for every file that changed."""
    mcp_path: str | None
    """The MCP config our server was removed from, if it was registered."""

    @property
    def changed(self) -> bool:
        return bool(self.hooks_removed or self.mcp_path)


@dataclass(frozen=True)
class InstallState:
    hook_events: Mapping[Scope, tuple[str, ...]]
    """Claude Code events running our hooks, per scope (scopes without any are omitted)."""
    mcp_registered: bool
    plugin: bool = False
    """The Ensemble Claude Code plugin is enabled for this clone (it brings the hooks)."""
    outdated: tuple[Scope, ...] = ()
    """Scopes whose Ensemble hooks differ from what this version installs (an older matcher, say)."""
    mcp_wanted: bool = True
    """False after ``ensemble up --no-mcp``: no MCP server is the setup, not a fault."""

    @property
    def mcp_ready(self) -> bool:
        """The MCP server is set up as this clone wants: registered, or turned off on purpose."""
        return self.mcp_registered or not self.mcp_wanted

    @property
    def hooked(self) -> bool:
        """Something runs our hooks here: the clone's settings or the plugin."""
        return bool(self.hook_events) or self.plugin


def claude_config_dir() -> str:
    """Claude Code's user folder (``CLAUDE_CONFIG_DIR``, else ``~/.claude``)."""
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def plugin_enabled(root: str) -> bool:
    """Whether Claude Code enables the Ensemble plugin in *root*: ``enabledPlugins`` in the user's,
    the project's and the clone's settings, the later overriding the earlier, as Claude Code reads them.

    Never in a Claude Code cloud session: there a plugin the repository enables didn't load (measured
    2026-12-23), so the clone needs hooks of its own."""
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        return False
    enabled = False
    for path in (
        os.path.join(claude_config_dir(), "settings.json"),
        settings_path(root, "project"),
        settings_path(root, "local"),
    ):
        try:
            plugins = read_json_object(path).get("enabledPlugins")
        except SettingsFileError:
            continue
        if not isinstance(plugins, Mapping):
            continue
        for key, value in plugins.items():
            if isinstance(key, str) and key.split("@", 1)[0] == PLUGIN_NAME and isinstance(value, bool):
                enabled = value
    return enabled


def repo_hooks(root: str) -> bool:
    """Whether the clone's own settings (either scope) run our hooks."""
    for scope in SCOPES:
        try:
            if installed_events(read_json_object(settings_path(root, scope))):
                return True
        except SettingsFileError:
            continue
    return False


def install(root: str, scope: Scope, *, statusline: bool = False) -> InstallReport:
    """Install (or refresh) our hooks in *scope* and register the MCP server. Idempotent.

    With *statusline*, also show Ensemble in Claude Code's status line (never replacing the user's own).
    """
    remember_interpreter(root)
    target = settings_path(root, scope)
    if not mcp_wanted(root):
        removed = None if tracked(root, MCP_FILE) else remove_mcp_server(root)  # a team's file: not ours to edit
        return _install_hooks(root, scope, statusline=statusline, mcp_file=removed)
    if scope == "local" and plugin_enabled(root) and not repo_hooks(root):
        # The plugin runs the hooks: only the MCP server goes in the clone (plugins/ensemble/README.md)
        mcp_file = mcp_path(root)
        mcp = read_json_object(mcp_file)
        mcp_changed = _mcp_servers(mcp, mcp_file).get(MCP_SERVER_NAME) != mcp_entry(scope)
        if mcp_changed:
            write_json_object(mcp_file, with_mcp_server(mcp, scope, mcp_file))
        return InstallReport(scope, target, 0, False, None, mcp_file, mcp_changed, None, plugin=True)
    if scope == "local" and installed_events(read_json_object(settings_path(root, "project"))):
        # The team's committed hooks already run this clone's install (see launcher): adding local ones
        # would run every hook twice, and removing the committed ones would break teammates on commit.
        mcp_file = mcp_path(root)
        mcp = read_json_object(mcp_file)
        mcp_changed = MCP_SERVER_NAME not in _mcp_servers(mcp, mcp_file)
        if mcp_changed:
            write_json_object(mcp_file, with_mcp_server(mcp, "project", mcp_file))
        project = settings_path(root, "project")
        return InstallReport("project", project, len(HOOK_SPECS), True, None, mcp_file, mcp_changed, None)
    report = _install_hooks(root, scope, statusline=statusline, mcp_file=None)
    mcp_file = mcp_path(root)
    mcp = read_json_object(mcp_file)
    mcp_changed = _mcp_servers(mcp, mcp_file).get(MCP_SERVER_NAME) != mcp_entry(scope)
    if mcp_changed:
        write_json_object(mcp_file, with_mcp_server(mcp, scope, mcp_file))
    return dataclasses.replace(report, mcp_path=mcp_file, mcp_changed=mcp_changed)


def _install_hooks(root: str, scope: Scope, *, statusline: bool, mcp_file: str | None) -> InstallReport:
    """Our hooks in *scope* (and the status line); *mcp_file* is the MCP file this install changed, if any."""
    target = settings_path(root, scope)
    if scope == "local" and plugin_enabled(root) and not repo_hooks(root):
        return InstallReport(scope, target, 0, False, None, mcp_path(root), bool(mcp_file), None, plugin=True)
    if scope == "local" and installed_events(read_json_object(settings_path(root, "project"))):
        project = settings_path(root, "project")
        return InstallReport("project", project, len(HOOK_SPECS), True, None, mcp_path(root), bool(mcp_file), None)
    settings, replaced = strip_hooks(read_json_object(target))
    settings = add_hooks(settings, scope)
    outcome: StatusLineOutcome | None = None
    if statusline:
        settings, outcome = with_statusline(settings, scope)
    write_json_object(target, settings)

    moved_from = None
    other = settings_path(root, "local")  # only ever from local to project: never edit committed hooks away
    if scope == "project" and os.path.exists(other):
        other_settings, removed = strip_hooks(read_json_object(other))
        if removed:
            write_json_object(other, other_settings)
            moved_from = other
    return InstallReport(
        scope, target, len(HOOK_SPECS), bool(replaced), moved_from, mcp_path(root), bool(mcp_file), outcome
    )


def remove_mcp_server(root: str) -> str | None:
    """Take our server out of the clone's ``.mcp.json`` (the file goes if nothing else is in it); the file
    changed, if it was."""
    mcp_file = mcp_path(root)
    mcp = read_json_object(mcp_file)
    if MCP_SERVER_NAME not in _mcp_servers(mcp, mcp_file):
        return None
    remaining = without_mcp_server(mcp, mcp_file)
    if remaining is None:
        os.remove(mcp_file)
    else:
        write_json_object(mcp_file, remaining)
    return mcp_file


def uninstall(root: str) -> UninstallReport:
    """Remove our hooks from both scopes and our MCP server; everything else is left untouched."""
    removed: list[tuple[str, int]] = []
    for scope in SCOPES:
        path = settings_path(root, scope)
        if not os.path.exists(path):
            continue
        settings, count = strip_hooks(read_json_object(path))
        settings, had_statusline = without_statusline(settings)
        if (count or had_statusline) and not settings:
            os.remove(path)  # nothing of the user's left in it
        elif count or had_statusline:
            write_json_object(path, settings)
        if count:
            removed.append((path, count))

    return UninstallReport(tuple(removed), remove_mcp_server(root))


def remember_interpreter(root: str) -> None:
    """Record this interpreter in the clone's git config (see :func:`launcher`). Best effort."""
    import subprocess  # noqa: PLC0415 (installer only: hooks never import this module's callers)

    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            ["git", "config", "--local", PYTHON_KEY, interpreter()],
            cwd=root,
            capture_output=True,
            timeout=10,
            check=False,
        )


def mcp_wanted(root: str) -> bool:
    """Whether this clone's agents get Ensemble's MCP server (``ensemble up --no-mcp`` turns it off)."""
    import subprocess  # noqa: PLC0415

    try:
        res = subprocess.run(
            ["git", "config", "--get", "--type=bool", MCP_KEY],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    return res.stdout.strip() != "false"


def tracked(root: str, rel: str) -> bool:
    """Whether git tracks *rel* in *root* (a file the team shares)."""
    import subprocess  # noqa: PLC0415

    try:
        res = subprocess.run(
            ["git", "ls-files", "--error-unmatch", rel], cwd=root, capture_output=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


def set_mcp_wanted(root: str, wanted: bool) -> None:
    """Remember (in the clone's git config) whether its agents get the MCP server."""
    import subprocess  # noqa: PLC0415

    args = ["--unset", MCP_KEY] if wanted else [MCP_KEY, "false"]
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["git", "config", "--local", *args], cwd=root, capture_output=True, timeout=10, check=False)


def recorded_interpreter(root: str) -> str | None:
    import subprocess  # noqa: PLC0415

    try:
        res = subprocess.run(
            ["git", "config", "--get", PYTHON_KEY],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    path = res.stdout.strip()
    return path if path and os.access(path, os.X_OK) else None


def mcp_importable(python: str | None = None) -> bool:
    """Whether *python* (default: this interpreter) can run Ensemble's MCP server (has the ``mcp`` extra)."""
    if python is None or os.path.realpath(python) == os.path.realpath(sys.executable):
        import importlib.util  # noqa: PLC0415

        return importlib.util.find_spec("mcp") is not None
    import subprocess  # noqa: PLC0415

    try:
        res = subprocess.run([python, "-c", "import mcp"], capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


def _our_groups(settings: Mapping[str, Any]) -> dict[str, list[Any]]:
    """Per Claude Code event, the hook groups that run Ensemble (to compare with what we'd write)."""
    hooks = settings.get("hooks")
    if not isinstance(hooks, Mapping):
        return {}
    return {
        event: [
            g
            for g in groups
            if isinstance(g, Mapping)
            and isinstance(g.get("hooks"), list)
            and any(is_ensemble_hook(h) for h in g["hooks"])
        ]
        for event, groups in hooks.items()
        if isinstance(groups, list)
    }


def hooks_current(settings: Mapping[str, Any], scope: Scope) -> bool:
    """Whether the Ensemble hooks in *settings* are exactly those this version installs."""
    ours = {event: groups for event, groups in _our_groups(settings).items() if groups}
    return ours == _our_groups(add_hooks({}, scope))


def inspect(root: str) -> InstallState:
    """What is currently installed under *root* (read-only)."""
    found = {scope: read_json_object(settings_path(root, scope)) for scope in SCOPES}
    events = {scope: installed_events(settings) for scope, settings in found.items()}
    mcp_file = mcp_path(root)
    return InstallState(
        hook_events={scope: e for scope, e in events.items() if e},
        mcp_registered=MCP_SERVER_NAME in _mcp_servers(read_json_object(mcp_file), mcp_file),
        plugin=plugin_enabled(root),
        outdated=tuple(scope for scope in SCOPES if events[scope] and not hooks_current(found[scope], scope)),
        mcp_wanted=mcp_wanted(root),
    )
