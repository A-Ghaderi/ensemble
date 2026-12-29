"""Write (and remove) Ensemble's hooks and MCP server in another agent's project configuration.

==========  ========================================  =============================
Agent       Hooks                                     MCP server
==========  ========================================  =============================
codex       ``.codex/hooks.json``                     ``.codex/config.toml``
gemini      ``.gemini/settings.json`` (``hooks``)     same file (``mcpServers``)
cursor      ``.cursor/hooks.json``                    ``.cursor/mcp.json``
==========  ========================================  =============================

Commands go through :func:`..claude_code.installer.launcher`, so the files can be committed: each clone
runs its own install. Our entries are recognised by ``ensemble hook`` in their command; everything else
in these files is left as it is.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from ..claude_code.installer import (
    HOOK_MARKER,
    MCP_SERVER_NAME,
    SettingsFileError,
    launcher,
    mcp_wanted,
    read_json_object,
    remember_interpreter,
    tracked,
    write_json_object,
)

JsonObject = dict[str, Any]

AGENTS: Final = ("codex", "gemini", "cursor")


@dataclass(frozen=True)
class Event:
    native: str
    matcher: str | None
    timeout: int
    """Seconds."""


CODEX_EVENTS: Final = (
    Event("SessionStart", None, 10),
    Event("UserPromptSubmit", None, 10),
    Event("PreToolUse", "apply_patch|Edit|Write|Bash", 5),  # Codex edits through the shell as often as not
    Event("PostToolUse", None, 10),  # every tool: team updates reach the agent within one step
    Event("Stop", None, 10),
    Event("SessionEnd", None, 3),  # Codex caps SessionEnd hooks at 3 s
)
GEMINI_EVENTS: Final = (
    Event("SessionStart", "", 10),
    Event("BeforeAgent", "", 10),
    Event("BeforeTool", "write_file|replace", 5),
    Event("AfterTool", "*", 10),
    Event("AfterAgent", "", 10),
    Event("SessionEnd", "", 10),
)
CURSOR_EVENTS: Final = (
    Event("sessionStart", None, 10),
    Event("beforeSubmitPrompt", None, 10),
    Event("afterFileEdit", None, 10),
    Event("stop", None, 10),
    Event("sessionEnd", None, 10),
)

FILES: Final[Mapping[str, tuple[str, str]]] = {
    "codex": (".codex/hooks.json", ".codex/config.toml"),
    "gemini": (".gemini/settings.json", ".gemini/settings.json"),
    "cursor": (".cursor/hooks.json", ".cursor/mcp.json"),
}


NAMES: Final[Mapping[str, str]] = {"codex": "Codex CLI", "gemini": "Gemini CLI", "cursor": "Cursor"}
NOTES: Final[Mapping[str, str]] = {
    "codex": "Codex runs project hooks only once you trust them: open /hooks in Codex and approve Ensemble's.",
    "gemini": "Gemini CLI asks you to trust new project hooks the first time it starts here.",
    "cursor": "Cursor's hooks record prompts and edits and brief new sessions; team updates reach the agent "
    "through the MCP tools (enable the `ensemble` server in Cursor's MCP settings).",
}
CURSOR_NOTE_WITHOUT_MCP: Final = (
    "Cursor's hooks record prompts and edits and brief new sessions. Without the MCP server (--no-mcp) team "
    "updates reach the agent only when it runs `ensemble inbox`; its briefing says so."
)


def note(agent: str, *, mcp: bool = True) -> str:
    """What to know after setting *agent* up, with or without the MCP server."""
    return CURSOR_NOTE_WITHOUT_MCP if agent == "cursor" and not mcp else NOTES[agent]


def files(agent: str, *, mcp: bool = True) -> list[str]:
    """The files Ensemble writes for *agent*, with or without the MCP server."""
    return sorted(set(FILES[agent] if mcp else FILES[agent][:1]))


_PROBES: Final[Mapping[str, tuple[str, str, str]]] = {
    # agent: (command on PATH, folder in the home directory, macOS app)
    "codex": ("codex", ".codex", ""),
    "gemini": ("gemini", ".gemini", ""),
    "cursor": ("cursor", ".cursor", "Cursor.app"),
}


def detected(
    home: str | None = None, which: Callable[[str], str | None] = shutil.which, apps: str = "/Applications"
) -> list[str]:
    """The agents (besides Claude Code) this machine has: their command, home folder or macOS app exists."""
    home = home or os.path.expanduser("~")
    return [
        agent
        for agent, (binary, folder, app) in _PROBES.items()
        if which(binary)
        or os.path.isdir(os.path.join(home, folder))
        or (app and os.path.isdir(os.path.join(apps, app)))
    ]


def command(agent: str, native: str) -> str:
    return launcher(f"hook --agent {agent} {native}")


def mcp_entry() -> JsonObject:
    return {"command": "sh", "args": ["-c", launcher("mcp")]}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _ours(entry: object) -> bool:
    return isinstance(entry, Mapping) and HOOK_MARKER in str(entry.get("command", ""))


# --------------------------------------------------------------------------- hook files


def _strip_grouped(hooks: Mapping[str, Any]) -> JsonObject:
    """Codex and Gemini: ``{event: [{matcher, hooks: [handler]}]}`` without our handlers."""
    out: JsonObject = {}
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            out[event] = groups
            continue
        kept = []
        for group in groups:
            if isinstance(group, Mapping) and isinstance(group.get("hooks"), list):
                handlers = [h for h in group["hooks"] if not _ours(h)]
                if handlers:
                    kept.append({**group, "hooks": handlers})
            else:
                kept.append(group)
        if kept:
            out[event] = kept
    return out


def _strip_flat(hooks: Mapping[str, Any]) -> JsonObject:
    """Cursor: ``{event: [{command}]}`` without ours."""
    out: JsonObject = {}
    for event, entries in hooks.items():
        kept = [e for e in entries if not _ours(e)] if isinstance(entries, list) else entries
        if kept:
            out[event] = kept
    return out


def with_hooks(agent: str, config: Mapping[str, Any]) -> JsonObject:
    hooks = _mapping(config.get("hooks"))
    if agent == "cursor":
        merged = _strip_flat(hooks)
        for e in CURSOR_EVENTS:
            merged.setdefault(e.native, []).append({"command": command(agent, e.native), "timeout": e.timeout})
        return {**config, "version": config.get("version", 1), "hooks": merged}
    merged = _strip_grouped(hooks)
    for e in CODEX_EVENTS if agent == "codex" else GEMINI_EVENTS:
        handler: JsonObject = {"type": "command", "command": command(agent, e.native)}
        if agent == "gemini":
            handler.update(name=f"ensemble-{e.native}", timeout=e.timeout * 1000)  # Gemini counts milliseconds
        else:
            handler["timeout"] = e.timeout
        group: JsonObject = {"hooks": [handler]}
        if e.matcher is not None:
            group = {"matcher": e.matcher, **group}
        merged.setdefault(e.native, []).append(group)
    return {**config, "hooks": merged}


def without_hooks(agent: str, config: Mapping[str, Any]) -> tuple[JsonObject, bool]:
    hooks = config.get("hooks")
    if not isinstance(hooks, Mapping):
        return dict(config), False
    stripped = _strip_flat(hooks) if agent == "cursor" else _strip_grouped(hooks)
    if stripped == hooks:
        return dict(config), False
    rest = {k: v for k, v in config.items() if k != "hooks"}
    if stripped:
        rest["hooks"] = stripped
    elif agent == "cursor":
        rest.pop("version", None)
    return rest, True


# --------------------------------------------------------------------------- Codex's TOML

_CODEX_TABLE: Final = f"[mcp_servers.{MCP_SERVER_NAME}]"
_TABLE_RE: Final = re.compile(r"(?ms)^\[mcp_servers\.ensemble\]\n.*?(?=^\[|\Z)")


def codex_mcp_block() -> str:
    entry = mcp_entry()
    args = ", ".join(json.dumps(a) for a in entry["args"])  # JSON strings are valid TOML basic strings
    return f"{_CODEX_TABLE}\ncommand = {json.dumps(entry['command'])}\nargs = [{args}]\n"


def has_codex_mcp(root: str) -> bool:
    """Whether *root*'s ``.codex/config.toml`` has Ensemble's MCP server."""
    return _CODEX_TABLE in _read(os.path.join(root, FILES["codex"][1])).splitlines()


def has_mcp(root: str, agent: str) -> bool:
    """Whether *agent*'s config in *root* has Ensemble's MCP server."""
    if agent == "codex":
        return has_codex_mcp(root)
    try:
        servers = read_json_object(os.path.join(root, FILES[agent][1])).get("mcpServers")
    except SettingsFileError:
        return False
    return isinstance(servers, Mapping) and MCP_SERVER_NAME in servers


def with_codex_mcp(text: str) -> str:
    block = codex_mcp_block()
    if _TABLE_RE.search(text):
        return _TABLE_RE.sub(lambda _: block + "\n", text, count=1).rstrip("\n") + "\n"
    return (text.rstrip("\n") + "\n\n" if text.strip() else "") + block


def without_codex_mcp(text: str) -> str:
    return _TABLE_RE.sub("", text).rstrip("\n") + ("\n" if text.strip() else "")


# --------------------------------------------------------------------------- operations


@dataclass(frozen=True)
class AgentInstall:
    agent: str
    hooks_path: str
    mcp_path: str


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


CODEX_PLUGIN: Final = re.compile(r'^\[plugins\."ensemble@[^"]+"\]\s*$')


def codex_plugin_enabled(codex_home: str | None = None) -> bool:
    """Whether Codex has the Ensemble plugin installed and enabled (``[plugins."ensemble@…"]`` with
    ``enabled = true`` in ``$CODEX_HOME/config.toml``): its hooks then come from the plugin."""
    home = codex_home or os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
    inside = False
    for line in _read(os.path.join(home, "config.toml")).splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            inside = bool(CODEX_PLUGIN.match(stripped))
        elif inside and re.fullmatch(r"enabled\s*=\s*true", stripped):
            return True
    return False


def install(root: str, agent: str, *, hooks: bool = True) -> AgentInstall:
    """Install (or refresh) our hooks and MCP server for *agent*. Idempotent. Without *hooks* (an agent
    whose Ensemble plugin brings them), only the MCP server. A clone set up with ``--no-mcp`` gets no MCP
    server, and loses ours if it had one."""
    if agent not in AGENTS:
        raise ValueError(f"agent must be one of {', '.join(AGENTS)}")
    remember_interpreter(root)
    hooks_rel, mcp_rel = FILES[agent]
    hooks_path, mcp_path = os.path.join(root, hooks_rel), os.path.join(root, mcp_rel)
    if not mcp_wanted(root):
        if hooks:
            write_json_object(hooks_path, with_hooks(agent, read_json_object(hooks_path)))
        remove_mcp(root, agent, shared=False)
        return AgentInstall(agent, hooks_path, mcp_path)
    config = with_hooks(agent, read_json_object(hooks_path)) if hooks else read_json_object(hooks_path)
    if agent == "gemini":
        servers = _mapping(config.get("mcpServers"))
        config["mcpServers"] = {**servers, MCP_SERVER_NAME: mcp_entry()}
    if hooks or agent == "gemini":
        write_json_object(hooks_path, config)
    if agent == "codex":
        _write(mcp_path, with_codex_mcp(_read(mcp_path)))
    elif agent == "cursor":
        mcp = read_json_object(mcp_path)
        servers = _mapping(mcp.get("mcpServers"))
        write_json_object(mcp_path, {**mcp, "mcpServers": {**servers, MCP_SERVER_NAME: mcp_entry()}})
    return AgentInstall(agent, hooks_path, mcp_path)


def uninstall(root: str, agent: str) -> list[str]:
    """Remove our hooks and MCP server for *agent*; the files changed."""
    changed: list[str] = []
    hooks_path = os.path.join(root, FILES[agent][0])
    if os.path.exists(hooks_path):
        config, removed = without_hooks(agent, read_json_object(hooks_path))
        if removed:
            _replace_or_remove(hooks_path, config)
            changed.append(hooks_path)
    return sorted({*changed, *remove_mcp(root, agent)})


def _without_gemini_mcp(config: Mapping[str, Any]) -> JsonObject | None:
    """Gemini's settings without our MCP server, or ``None`` if it has none."""
    servers = config.get("mcpServers")
    if not (isinstance(servers, Mapping) and MCP_SERVER_NAME in servers):
        return None
    rest = {k: v for k, v in servers.items() if k != MCP_SERVER_NAME}
    return {k: v for k, v in config.items() if k != "mcpServers"} | ({"mcpServers": rest} if rest else {})


def remove_mcp(root: str, agent: str, *, shared: bool = True) -> list[str]:
    """Take our MCP server out of *agent*'s config; the files changed. Without *shared*, a config git
    tracks (the team's) is left alone."""
    changed: list[str] = []
    mcp_path = os.path.join(root, FILES[agent][1])
    if not shared and tracked(root, FILES[agent][1]):
        return changed
    if agent == "gemini" and os.path.exists(mcp_path):
        config = _without_gemini_mcp(read_json_object(mcp_path))
        if config is not None:
            _replace_or_remove(mcp_path, config)
            changed.append(mcp_path)
    elif agent == "codex" and os.path.exists(mcp_path):
        text = _read(mcp_path)
        stripped = without_codex_mcp(text)
        if stripped != text:
            if stripped.strip():
                _write(mcp_path, stripped)
            else:
                os.remove(mcp_path)
            changed.append(mcp_path)
    elif agent == "cursor" and os.path.exists(mcp_path):
        mcp = read_json_object(mcp_path)
        servers = mcp.get("mcpServers")
        if isinstance(servers, Mapping) and MCP_SERVER_NAME in servers:
            rest = {k: v for k, v in servers.items() if k != MCP_SERVER_NAME}
            _replace_or_remove(
                mcp_path, {**mcp, "mcpServers": rest} if rest else {k: v for k, v in mcp.items() if k != "mcpServers"}
            )
            changed.append(mcp_path)
    return sorted(set(changed))


def _replace_or_remove(path: str, data: Mapping[str, Any]) -> None:
    if data:
        write_json_object(path, data)
    else:
        os.remove(path)


def installed(root: str) -> list[str]:
    """The agents whose hooks are installed in *root*."""
    found = []
    for agent in AGENTS:
        path = os.path.join(root, FILES[agent][0])
        try:
            config = read_json_object(path)
        except SettingsFileError:  # a broken file of the user's: doctor reports it, not this listing
            continue
        hooks = config.get("hooks")
        if isinstance(hooks, Mapping) and without_hooks(agent, config)[1]:
            found.append(agent)
    return found
