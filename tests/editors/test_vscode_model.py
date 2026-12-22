"""The VS Code panel's logic (editors/vscode/model.js), run under JavaScriptCore, which macOS ships.

Skipped where there is no JavaScript engine (no jsc, no node). extension.js is parsed, not run: it needs
VS Code itself."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

EDITOR = Path(__file__).resolve().parents[2] / "editors" / "vscode"
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not (JSC.exists() or NODE), reason="no JavaScript engine")

PANEL = {
    "member": "alice",
    "online": True,
    "project": "shop",
    "team": [
        {"id": "ses_a", "member": "alice", "mine": True, "agent": "claude-code", "status": "active", "branch": "main",
         "focus": "cart", "seen": "just now", "intents": ["Cart totals"]},
        {"id": "ses_b", "member": "bob", "mine": False, "agent": "codex", "status": "idle", "branch": "",
         "focus": "tax", "seen": "2m ago", "intents": []},
    ],
    "inbox": [
        {"id": 7, "kind": "message", "severity": "info", "title": "Message from bob", "body": "«ok?»",
         "from": "bob", "path": None, "when": "1m ago"},
        {"id": 8, "kind": "edit_impact", "severity": "high", "title": "carol changed src/a.py", "body": "",
         "from": "--server=evil", "path": "src/a.py", "when": "now"},
    ],
    "approvals": {"required": True, "changes": [
        {"id": "0123456789ab", "path": "cart.py", "symbol": "total", "kind": "changed",
         "before": "def total(items)", "after": "def total(items, tax)", "used_in": ["checkout.py"], "approved": False},
        {"id": "ba9876543210", "path": "cart.py", "symbol": "old", "kind": "removed",
         "before": "def old()", "after": None, "used_in": ["a.py"], "approved": True},
    ]},
}  # fmt: skip

SCRIPT = r"""
function eq(a, b, what) {
  const x = JSON.stringify(a), y = JSON.stringify(b);
  if (x !== y) throw new Error(what + ': ' + x + ' !== ' + y);
}
function throws(fn, what) {
  try { fn(); } catch (e) { return; }
  throw new Error('did not throw: ' + what);
}
const m = typeof api !== 'undefined' ? api : require(MODEL);
const panel = PANEL;

// command lines: flags before `--`, teammate values after it, ids and names checked
eq(m.replyArgs('bob', '  hi there '), ['msg', '--', 'bob', 'hi there'], 'reply');
throws(() => m.replyArgs('--server=evil', 'x'), 'option as a name');
throws(() => m.replyArgs('bob', '   '), 'empty reply');
throws(() => m.replyArgs('bob', 'x'.repeat(2001)), 'long reply');
eq(m.approveArgs(['0123456789ab']), ['approve', '--yes', '--', '0123456789ab'], 'approve');
throws(() => m.approveArgs(['0123456789ab', '--all']), 'option among ids');
throws(() => m.approveArgs([]), 'nothing to approve');
eq(m.dismissArgs([7, '8']), ['inbox', '--dismiss', '7', '8'], 'dismiss');
throws(() => m.dismissArgs(['--json']), 'option as an id');
eq(m.checkArgs('-rf.py'), ['check', '--json', '--', '-rf.py'], 'a file named like an option');
eq(m.jsonArgs('panel'), ['panel', '--json'], 'json flag');

// the tree
const tree = m.panelTree(panel);
eq(tree.map((n) => n.id), ['approvals', 'inbox', 'team'], 'sections');
eq(tree[0].label, 'Approve interface changes (1)', 'only pending approvals');
eq(tree[0].description, 'land waits for you', 'required');
eq(tree[0].children[0].changeIds, ['0123456789ab'], 'change ids');
if (tree[0].children[0].tooltip.indexOf('after:  def total(items, tax)') < 0) throw new Error('approval detail');
eq(tree[1].children.map((n) => [n.contextValue, n.member]), [['note-reply', 'bob'], ['note', null]],
   'reply only to real names');
eq(tree[2].children.map((n) => [n.label, n.contextValue]),
   [['alice (you)', 'session'], ['bob', 'session-reply']], 'team');
eq(tree[2].children[0].children.map((n) => n.label), ['Cart totals'], 'intents under a session');
eq(m.badgeCount(panel), 2, 'badge: one approval, one message');
eq(m.newApprovals(null, panel).map((c) => c.id), ['0123456789ab'], 'new approval');
eq(m.newApprovals(panel, panel), [], 'seen already');
eq(m.short('a\n  b', 10), 'a b', 'one line');
eq(m.short('x'.repeat(200), 5), 'xxxx…', 'cut');

const offline = m.panelTree({ online: false, error: 'server down', team: [], inbox: [], approvals: { changes: [] } });
eq(offline.map((n) => n.id), ['inbox', 'team', 'offline'], 'offline sections');
eq(m.panelTree(null).map((n) => n.id), ['inbox', 'team'], 'no answer at all');
print('OK');
"""


def _run(script: str, tmp_path: Path) -> str:
    test = tmp_path / "test.js"
    if JSC.exists():
        test.write_text(f"load({json.dumps(str(EDITOR / 'model.js'))});\nconst PANEL = {json.dumps(PANEL)};\n{script}")
        cmd = [str(JSC), str(test)]
    else:
        prelude = f"const print = console.log; const MODEL = {json.dumps(str(EDITOR / 'model.js'))};"
        test.write_text(f"{prelude}\nconst PANEL = {json.dumps(PANEL)};\n{script}")
        cmd = [str(NODE), str(test)]
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
    return (done.stdout + done.stderr).strip()


def test_the_panel_model(tmp_path):
    assert _run(SCRIPT, tmp_path).endswith("OK")


def test_the_extension_parses(tmp_path):
    source = json.dumps((EDITOR / "extension.js").read_text())
    assert _run(f'new Function("require", "module", {source}); print("OK");', tmp_path).endswith("OK")
