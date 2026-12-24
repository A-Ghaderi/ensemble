"""Build the skills of `plugins/ensemble-agents`, the edition of the plugin for Claude's plugin directory.

The directory accepts hooks and scripts only from Verified organizations, and the name `ensemble` belongs
to a directory connector there (validation, 2026-12-23). So that edition is the four skills alone, under
the name `ensemble-agents`; `ensemble up` writes the hooks into each repository instead, as it does for
anyone without the hook-bearing plugin. Nor may a plugin lead to an MCP server it doesn't declare
(2026-12-24), so its setup runs `ensemble up --no-mcp`. Its skills are made from `plugins/ensemble/skills` by the
replacements below, so the two can't drift apart (`tests/unit/test_claude_plugin.py` runs `--check`).

    python scripts/directory_plugin.py          # write plugins/ensemble-agents/skills
    python scripts/directory_plugin.py --check  # exit 1 if they are out of date
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "plugins" / "ensemble" / "skills"
TARGET = ROOT / "plugins" / "ensemble-agents" / "skills"

# (skill, old, new): each old text must occur in that skill ("*": every skill, where present)
REPLACEMENTS: list[tuple[str, str, str]] = [
    ("*", "/ensemble:", "/ensemble-agents:"),
    (
        "setup",
        "This plugin brings the\nhooks; the `ensemble` command does the work.",
        "`ensemble up` writes\nEnsemble's hooks into the repository; the `ensemble` command does the work.",
    ),
    (
        "setup",
        "Teammates install the plugin and run its setup skill in their clone.",
        "Teammates install Ensemble and run this setup in their clone.",
    ),
    # The directory takes no plugin that leads to an MCP server it doesn't declare (2026-12-24): the edition
    # sets up without one, and its agents use the CLI for what the tools do.
    ("setup", "Run `ensemble up`. It joins\n  under", "Run `ensemble up --no-mcp`.\n  It joins under"),
    ("setup", "`ensemble up --as NAME`", "`ensemble up --no-mcp --as NAME`"),
    (
        "setup",
        "Ask the user for it and run it. If the team\n"
        "  set up GitHub login, `ensemble login` works instead (it shows a code to enter on github.com).",
        "Ask the user for it and run it (if the\n"
        "  team set up GitHub login, `ensemble login` works instead: it shows a code to enter on github.com).\n"
        "  Then run `ensemble up --no-mcp`.",
    ),
    ("setup", "checkouts on this machine*: `ensemble up`.", "checkouts on this machine*: `ensemble up --no-mcp`."),
    (
        "setup",
        "`ensemble up --git-sync`, then commit and push `.ensemble/team.json` (ask\n    first).",
        "`ensemble up --no-mcp --git-sync`, then commit and push\n    `.ensemble/team.json` (ask first).",
    ),
    (
        "setup",
        "`ensemble up --server URL --admin-token TOKEN` (the person who runs the server has\n    both).",
        "`ensemble up --no-mcp --server URL --admin-token TOKEN` (the person who runs\n    the server has both).",
    ),
    (
        "setup",
        "- In Claude Code: Ensemble's hooks are active now. Its tools (`declare_intent`, `send_message`, …)\n"
        "  come from the repository's `.mcp.json`: start a new Claude Code session to load them, and approve the\n"
        "  project's `ensemble` MCP server when Claude Code asks.",
        "- In Claude Code: start a new session to load the hooks `ensemble up` wrote into the repository's\n"
        "  `.claude/settings.local.json`. They brief the agent on teammates' work and warn it before it edits\n"
        "  theirs; the agent messages teammates and declares its work with the `ensemble` command\n"
        "  (`ensemble msg`, `ensemble intent`), as its briefing explains.",
    ),
    (
        "setup",
        "- In Codex: Codex runs a plugin's hooks only once you trust them. Open `/hooks` in Codex and approve\n"
        "  Ensemble's, then start a new session. Its tools come from the repository's `.codex/config.toml`, which\n"
        "  Codex reads once the project is trusted.",
        "- In Codex: if Codex is on this machine, `ensemble up` wrote its hooks too (`.codex/hooks.json`). Codex\n"
        "  runs them only once you trust them: open `/hooks` in Codex and approve Ensemble's, then start a new\n"
        "  session.",
    ),
]


def build() -> dict[Path, str]:
    """Every file of the edition's skills, by path, as it should be."""
    out: dict[Path, str] = {}
    for source in sorted(SOURCE.glob("*/SKILL.md")):
        skill = source.parent.name
        text = source.read_text(encoding="utf-8")
        for where, old, new in REPLACEMENTS:
            if where == "*":
                text = text.replace(old, new)
            elif where == skill:
                if old not in text:
                    raise SystemExit(f"{source}: no longer contains {old[:60]!r}: update {Path(__file__).name}")
                text = text.replace(old, new)
        out[TARGET / skill / "SKILL.md"] = text
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="exit 1 if the edition's skills are out of date")
    args = parser.parse_args()
    wanted = build()
    present = set(TARGET.glob("*/SKILL.md")) if TARGET.exists() else set()
    stale = sorted(
        str(p.relative_to(ROOT))
        for p, text in wanted.items()
        if not p.exists() or p.read_text(encoding="utf-8") != text  # not the locale's: cp1252 on Windows
    )
    extra = sorted(str(p.relative_to(ROOT)) for p in present - wanted.keys())
    if args.check:
        for name in stale + extra:
            print(f"out of date: {name} (run python scripts/{Path(__file__).name})")
        return 1 if stale or extra else 0
    for target, text in wanted.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    for name in extra:
        (ROOT / name).unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
