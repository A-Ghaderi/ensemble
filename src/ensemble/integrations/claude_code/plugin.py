"""``ensemble hook <event> --plugin``: a hook run by the Ensemble Claude Code plugin (stdlib only).

The plugin (``plugins/ensemble``) is installed once per user and its hooks fire in every project, so
its launcher (``scripts/hook.sh``) already returned without starting Python in a repository with no
``.ensemble/config.json``. Here, two more cases stay quiet:

* the clone's own settings run Ensemble's hooks (a team's committed ``.claude/settings.json``, or an
  older ``ensemble up``): those run, and the plugin's would count every event twice;
* this person hasn't joined the project yet: at session start they are told how, once; the agent is
  told nothing (it has nothing to coordinate with).

Everything else is the ordinary hook (:func:`.entry.main`).
"""

from __future__ import annotations

import json
import os
import sys
from typing import TextIO

from ...client.config import load_config
from ...paths import find_repo_root
from . import entry, installer

JOIN_HINT = (
    "Ensemble: this repository's team coordinates its coding agents, and you haven't joined yet. "
    "Run /ensemble:setup to join (or `ensemble join` / `ensemble up`)."
)


def project_dir() -> str:
    return os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()


def main(event: str, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Always returns 0, like every hook."""
    stdout = stdout or sys.stdout
    try:
        root = find_repo_root(project_dir()) or project_dir()
        if installer.repo_hooks(root):
            return 0
        cfg = load_config(root)
        if not cfg.complete:
            if event == "session-start" and cfg.server and cfg.project_id and not cfg.token:
                stdout.write(json.dumps({"systemMessage": JOIN_HINT}) + "\n")
                stdout.flush()
            return 0
    except Exception:  # fail open: a hiccup here must never break the agent
        entry.debug(f"plugin {event}: could not decide, running the hook")
    return entry.main(event, stdin, stdout)
