"""``ensemble hook --agent <agent> <native event>``: another agent's hook, run by the Claude Code handlers."""

from __future__ import annotations

import json
import sys
import time
import traceback
from typing import TextIO

from ..claude_code.entry import debug, is_quick, parse_payload, quick_updates, writes_nothing
from ..claude_code.render import HookOutput
from .dialects import DIALECTS, merge


def main(agent: str, native: str, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Always returns 0: a coordination hiccup must never break the agent."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    started = time.monotonic()
    try:
        raw = parse_payload(stdin.read())
        dialect = DIALECTS.get(agent)
        event = dialect.event(native) if dialect else None
        if dialect is None or event is None:
            debug(f"{agent} {native}: not an event Ensemble handles")
            return 0
        outputs: list[HookOutput | None] = []
        for payload in dialect.payloads(native, raw):
            if writes_nothing(event, payload):  # most shell commands: nothing to check, no Python import
                continue
            if is_quick(event, payload):
                outputs.append(quick_updates(event, payload))
            else:
                from ..claude_code.hooks import run  # noqa: PLC0415 (the network path)

                outputs.append(run(event, payload, agent=dialect.agent))
        reply = dialect.reply(native, merge(outputs))
        if reply:
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()
    except Exception:  # fail open on anything; details go to the debug log
        debug(f"{agent} {native}: internal error\n{traceback.format_exc()}")
        return 0
    debug(f"{agent} {native}: done in {(time.monotonic() - started) * 1000:.1f} ms")
    return 0
