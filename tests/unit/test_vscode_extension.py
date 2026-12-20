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
    code = (EXTENSION / "extension.js").read_text()
    assert set(re.findall(r"ensemble\(\['(\w+)'", code)) == {"status", "check"}
    assert "'dashboard'" in code
