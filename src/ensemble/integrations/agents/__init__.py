"""Hooks for coding agents other than Claude Code: Codex CLI, Gemini CLI and Cursor.

Each agent's hook payloads are translated to the shape :mod:`..claude_code.hooks` already handles, and
its replies back to the agent's own format (:mod:`.dialects`). :mod:`.installer` writes each agent's
hook and MCP configuration. Agents without hooks (Aider, or anything else) run under ``ensemble run``
(:mod:`.wrap`): the checkout's daemon then records the files they change as their session's edits.
"""
