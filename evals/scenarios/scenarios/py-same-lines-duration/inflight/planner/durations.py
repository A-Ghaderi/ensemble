"""Durations written the way people type them."""

import re

UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 7 * 86400}


def parse_duration(text: str) -> int:
    """``"30m"`` -> ``1800``: the number of seconds. A bare number means minutes."""
    found = re.fullmatch(r"\s*(\d+)\s*([smhdw]?)\s*", text.lower())
    if not found:
        raise ValueError(f"not a duration: {text!r} (try 30m, 2h or 1d)")
    return int(found[1]) * UNITS[found[2] or "m"]
