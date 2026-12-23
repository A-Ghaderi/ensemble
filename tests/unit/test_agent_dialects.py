"""Other agents' hooks: Codex patches, payload translation, replies, and their config files."""

from __future__ import annotations

import json

import pytest

from ensemble.integrations.agents import installer, patch
from ensemble.integrations.agents.dialects import DIALECTS, merge

PATCH = """*** Begin Patch
*** Update File: src/app.py
@@ def main():
 def main():
-    return 1
+    return 2
@@
 x = 1
+y = 2
*** Add File: src/new.py
+def fresh():
+    return 0
*** Delete File: src/old.py
*** Update File: src/a.py
*** Move to: src/b.py
@@
-a
+b
*** End Patch
"""


def test_a_codex_patch_is_one_claude_edit_per_file():
    assert patch.as_tool_calls({"command": PATCH}) == [
        (
            "MultiEdit",
            {
                "file_path": "src/app.py",
                "edits": [
                    {"old_string": "def main():\n    return 1", "new_string": "def main():\n    return 2"},
                    {"old_string": "x = 1", "new_string": "x = 1\ny = 2"},
                ],
            },
        ),
        ("Write", {"file_path": "src/new.py", "content": "def fresh():\n    return 0\n"}),
        ("Write", {"file_path": "src/old.py", "content": ""}),
        ("MultiEdit", {"file_path": "src/b.py", "edits": [{"old_string": "a", "new_string": "b"}]}),
    ]
    assert patch.as_tool_calls({"command": ["apply_patch", PATCH]})[0][0] == "MultiEdit"  # exec form
    assert patch.as_tool_calls({"command": "ls"}) == []


def test_codex_payloads_are_claude_shaped_and_replies_pass_through():
    codex = DIALECTS["codex"]
    assert codex.event("PreToolUse") == "pre-tool-use"
    raw = {"session_id": "c1", "cwd": "/r", "tool_name": "apply_patch", "tool_input": {"command": PATCH}}
    payloads = codex.payloads("PreToolUse", raw)
    assert [p["tool_name"] for p in payloads] == ["MultiEdit", "Write", "Write", "MultiEdit"]
    assert all(p["session_id"] == "c1" and p["cwd"] == "/r" for p in payloads)
    shell = codex.payloads("PostToolUse", {"session_id": "c1", "tool_name": "Bash", "tool_input": {}})
    assert shell[0]["tool_name"] == "Bash"
    out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "x"}}
    assert codex.reply("PreToolUse", out) == out


def test_gemini_events_tools_and_replies():
    gemini = DIALECTS["gemini"]
    assert [gemini.event(e) for e in ("BeforeAgent", "BeforeTool", "AfterTool", "AfterAgent", "Notification")] == [
        "user-prompt-submit",
        "pre-tool-use",
        "post-tool-use",
        "stop",
        None,
    ]
    raw = {"session_id": "g", "cwd": "/r", "tool_name": "replace", "tool_input": {"file_path": "a.py"}}
    assert gemini.payloads("BeforeTool", raw)[0]["tool_name"] == "Edit"
    deny = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "claimed",
        }
    }
    assert gemini.reply("BeforeTool", deny) == {"decision": "deny", "reason": "claimed"}
    assert gemini.reply("AfterAgent", {"decision": "block", "reason": "read this"}) == {
        "decision": "deny",
        "reason": "read this",
    }
    ctx = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "news"}}
    assert gemini.reply("AfterTool", ctx) == {
        "hookSpecificOutput": {"hookEventName": "AfterTool", "additionalContext": "news"}
    }


def test_gemini_takes_the_project_from_its_variable(monkeypatch):
    monkeypatch.setenv("GEMINI_PROJECT_DIR", "/proj")
    assert DIALECTS["gemini"].payloads("SessionStart", {"session_id": "g"})[0]["cwd"] == "/proj"


def test_cursor_conversation_workspace_and_file_edits():
    cursor = DIALECTS["cursor"]
    raw = {
        "conversation_id": "conv",
        "workspace_roots": ["/r"],
        "file_path": "/r/a.py",
        "edits": [{"old_string": "1", "new_string": "2"}],
    }
    (p,) = cursor.payloads("afterFileEdit", raw)
    assert (p["session_id"], p["cwd"], p["tool_name"]) == ("conv", "/r", "MultiEdit")
    assert p["tool_input"] == {"file_path": "/r/a.py", "edits": [{"old_string": "1", "new_string": "2"}]}
    assert cursor.reply("beforeSubmitPrompt", None) == {"continue": True}
    brief = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "team"}}
    assert cursor.reply("sessionStart", brief) == {"additional_context": "team"}
    assert cursor.reply("afterFileEdit", brief) is None


def test_merge_lets_a_denial_win_and_joins_contexts():
    a = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "one"}}
    b = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "two"}}
    d = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "no",
        }
    }
    assert merge([a, None, b])["hookSpecificOutput"]["additionalContext"] == "one\n\ntwo"
    assert merge([a, d, b]) is d
    assert merge([None, None]) is None


# --------------------------------------------------------------------------- config files


@pytest.mark.parametrize("agent", installer.AGENTS)
def test_install_is_idempotent_keeps_the_users_own_entries_and_uninstalls_cleanly(tmp_path, agent):
    hooks_rel, mcp_rel = installer.FILES[agent]
    hooks_file, mcp_file = tmp_path / hooks_rel, tmp_path / mcp_rel
    hooks_file.parent.mkdir(parents=True, exist_ok=True)
    mine = {"command": "my-linter"}
    if agent == "cursor":
        hooks_file.write_text(json.dumps({"version": 1, "hooks": {"afterFileEdit": [mine]}}))
    else:
        event = "PostToolUse" if agent == "codex" else "AfterTool"
        hooks_file.write_text(json.dumps({"hooks": {event: [{"hooks": [{"type": "command", **mine}]}]}, "theme": "x"}))
    if agent == "codex":
        mcp_file.write_text('model = "o4"\n\n[mcp_servers.other]\ncommand = "x"\n')

    installer.install(str(tmp_path), agent)
    first = hooks_file.read_text(), mcp_file.read_text()
    installer.install(str(tmp_path), agent)
    assert (hooks_file.read_text(), mcp_file.read_text()) == first  # idempotent
    assert installer.installed(str(tmp_path)) == [agent]
    config = json.loads(hooks_file.read_text())
    assert "my-linter" in json.dumps(config)
    assert sum("hook --agent" in json.dumps(v) for v in config["hooks"].values()) >= 5
    if agent == "codex":
        tomllib = pytest.importorskip("tomllib")  # reading TOML back needs Python 3.11+
        toml = tomllib.loads(mcp_file.read_text())
        assert toml["model"] == "o4"
        assert toml["mcp_servers"]["other"]["command"] == "x"
        assert toml["mcp_servers"]["ensemble"]["command"] == "sh"
        assert "-m ensemble mcp" in toml["mcp_servers"]["ensemble"]["args"][1]
    else:
        servers = json.loads(mcp_file.read_text())["mcpServers"]
        assert servers["ensemble"]["command"] == "sh"

    changed = installer.uninstall(str(tmp_path), agent)
    assert changed
    assert installer.installed(str(tmp_path)) == []
    left = json.loads(hooks_file.read_text())
    assert "my-linter" in json.dumps(left)
    assert "ensemble" not in json.dumps(left)
    if agent == "codex":
        assert "ensemble" not in mcp_file.read_text()
        assert "[mcp_servers.other]" in mcp_file.read_text()
    elif agent == "cursor":
        assert not mcp_file.exists()  # it held only our server


def test_gemini_and_codex_specifics(tmp_path):
    installer.install(str(tmp_path), "gemini")
    gemini = json.loads((tmp_path / ".gemini" / "settings.json").read_text())
    (group,) = gemini["hooks"]["BeforeTool"]
    assert group["matcher"] == "write_file|replace"
    assert group["hooks"][0]["timeout"] == 5000  # milliseconds
    installer.install(str(tmp_path), "codex")
    codex = json.loads((tmp_path / ".codex" / "hooks.json").read_text())
    assert codex["hooks"]["PreToolUse"][0]["matcher"] == "apply_patch|Edit|Write|Bash"
    assert "matcher" not in codex["hooks"]["PostToolUse"][0]  # every tool
    assert codex["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"] == 3
