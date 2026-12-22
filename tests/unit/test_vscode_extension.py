"""The VS Code extension's manifest and code agree (no Node here, so this is the check we can run)."""

import json
import re
from pathlib import Path

EXTENSION = Path(__file__).resolve().parents[2] / "editors" / "vscode"


def test_manifest_commands_are_registered() -> None:
    manifest = json.loads((EXTENSION / "package.json").read_text())
    code = (EXTENSION / manifest["main"]).read_text()
    declared = {c["command"] for c in manifest["contributes"]["commands"]}
    registered = set(re.findall(r"registerCommand\('([\w.]+)'", code))
    assert declared == registered
    used = set(re.findall(r"get\('(\w+)'\)", code))
    settings = {key.removeprefix("ensemble.") for key in manifest["contributes"]["configuration"]["properties"]}
    assert used <= settings


def test_extension_only_runs_documented_cli_commands() -> None:
    from ensemble.cli.app import build_parser

    code = (EXTENSION / "extension.js").read_text() + (EXTENSION / "model.js").read_text()
    lists = re.findall(r"(?:return|run\()\s*\[\s*'([\w-]+)'", code)  # argument lists start with the command
    built = re.findall(r"jsonArgs\('([\w-]+)'", code)
    run = {name for name in [*lists, *built] if not name.startswith("-")}
    assert run == {"panel", "check", "msg", "inbox", "approve", "digest", "dashboard"}
    parser = build_parser()
    commands = next(a for a in parser._actions if a.dest == "command").choices
    assert run <= set(commands)


def test_the_panel_icon_is_shipped() -> None:
    manifest = json.loads((EXTENSION / "package.json").read_text())
    assert (EXTENSION / manifest["contributes"]["viewsContainers"]["activitybar"][0]["icon"]).is_file()
