"""``ensemble hook --agent codex <event> --plugin``: a hook run by the Ensemble Codex plugin (stdlib only).

Like the Claude Code plugin (:mod:`..claude_code.plugin`), its hooks fire in every project, and its
launcher already returned where the repository has no ``.ensemble/config.json``. Here, two more cases
stay quiet:

* the clone's own ``.codex/hooks.json`` runs Ensemble's hooks (an ``ensemble up`` from before the plugin):
  those run, and the plugin's would count every event twice;
* this person hasn't joined the project yet: at session start they are told how, once.

Everything else is the ordinary agent hook (:func:`.entry.main`).
"""

from __future__ import annotations

import json
import os
import sys
from typing import TextIO

from ...client.config import load_config
from ...paths import find_repo_root
from ..claude_code.entry import debug
from . import entry, installer

JOIN_HINT = (
    "Ensemble: this repository's team coordinates its coding agents, and you haven't joined yet. "
    "Ask Codex to set up Ensemble (the ensemble setup skill), or run `ensemble join`."
)
SESSION_START = {"codex": "SessionStart"}


def main(agent: str, native: str, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Always returns 0, like every hook."""
    stdout = stdout or sys.stdout
    try:
        here = os.getcwd()
        root = find_repo_root(here) or here
        if agent in installer.installed(root):
            return 0
        cfg = load_config(root)
        if not cfg.complete:
            if native == SESSION_START.get(agent) and cfg.server and cfg.project_id and not cfg.token:
                stdout.write(json.dumps({"systemMessage": JOIN_HINT}) + "\n")
                stdout.flush()
            return 0
    except Exception:  # fail open: a hiccup here must never break the agent
        debug(f"plugin {agent} {native}: could not decide, running the hook")
    return entry.main(agent, native, stdin, stdout)
