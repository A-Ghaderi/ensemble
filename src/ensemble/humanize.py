"""Human-friendly rendering of times and text, shared by every surface that talks to people or agents."""

from __future__ import annotations

import time


def _span(seconds: int) -> str:
    if seconds < 3600:
        return f"{max(1, seconds // 60)}m"
    if seconds < 86400:
        return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m"
    return f"{seconds // 86400}d"


def ago(ts: float | None, now: float | None = None, *, never: str = "never") -> str:
    """``"just now"``, ``"4m ago"``, ``"3h ago"``, ``"2d ago"``."""
    if not ts:
        return never
    seconds = max(0, int((now if now is not None else time.time()) - ts))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


def remaining(ts: float | None, now: float | None = None) -> str:
    """Time left until *ts*: ``"5m"``, ``"1h59m"``, ``"3d"``, or ``"expired"``."""
    if not ts:
        return "no expiry"
    seconds = int(ts - (now if now is not None else time.time()))
    return "expired" if seconds <= 0 else _span(seconds)


def until(ts: float | None, now: float | None = None) -> str:
    """``"in 5m"`` / ``"in 1h59m"`` / ``"expired"``."""
    left = remaining(ts, now)
    return left if left in ("expired", "no expiry") else f"in {left}"


def truncate(text: str | None, limit: int, *, marker: str = "…") -> str:
    """Strip *text* and cut it to at most *limit* characters (keeps line breaks)."""
    text = (text or "").strip()
    return text if len(text) <= limit else text[: max(0, limit - len(marker))] + marker


def one_line(text: str | None, limit: int) -> str:
    """Collapse whitespace to single spaces, then :func:`truncate`."""
    return truncate(" ".join((text or "").split()), limit)


def code_list(items: list[str] | tuple[str, ...] | None, limit: int = 6) -> str:
    """Markdown inline-code list: ```a`, `b` (+3 more)``."""
    values = list(items or [])
    out = ", ".join(f"`{v}`" for v in values[:limit])
    if len(values) > limit:
        out += f" (+{len(values) - limit} more)"
    return out
